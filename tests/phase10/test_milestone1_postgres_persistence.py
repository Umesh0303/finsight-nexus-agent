"""Phase 10 Milestone 1: PostgreSQL Persistence, Unit of Work & Fencing Token Tests."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio
from psycopg import sql
from pydantic import SecretStr
from src.api.exceptions import AppError
from src.approvals.catalog import ActionType, ResourceType, RiskTier
from src.approvals.schemas import (
    ApprovalMetadata,
    ApprovalRequest,
    ApprovalStatus,
    compute_canonical_payload_hash,
)
from src.audit.models import AuditEvent, AuditEventType
from src.config.settings import Settings
from src.data_access.db import (
    InvalidStateTransitionError,
    PostgresDatabase,
    StaleFencingTokenError,
)
from src.data_access.postgres_repos import (
    PostgresApprovalRepository,
    PostgresAuditRepository,
    PostgresExecutionRepository,
    PostgresTaskRepository,
    PostgresVerificationRepository,
)
from src.data_access.test_safety import (
    TestEnvironmentSafetyError,
    render_milestone1_migration_sql,
    validate_isolated_test_target,
    validate_safe_schema_name,
)
from src.execution.schemas import (
    ActionProposal,
    ExecutionOutcome,
    ExecutionStatus,
    VerificationResult,
    VerificationStatus,
)
from src.execution.verifier import VerificationRecord
from src.identity.models import DashboardRole, DataScope
from src.schemas.tasks import AgentName, TaskStatus

_MIGRATION_PATH = Path("migrations/0001_milestone1_agent_system_core.sql")
_NOW = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
_TEST_SCHEMA_TABLES = (
    "verification_records",
    "action_executions",
    "approval_decisions",
    "approval_requests",
    "task_outbox",
    "task_execution_states",
    "action_proposals",
    "agent_tasks",
    "audit_logs",
)


def _resolve_test_dsn() -> str | None:
    env_dsn = os.environ.get("NEXUS_TEST_DATABASE_URL", "").strip()
    if env_dsn:
        return env_dsn
    return None


def _resolve_application_dsn() -> str | None:
    return os.environ.get("DATABASE_URL", "").strip() or None


class _RecordingCleanupDb:
    schema = "agent_system_test"

    def __init__(self) -> None:
        self.statements: list[str] = []

    @asynccontextmanager
    async def unit_of_work(self) -> AsyncIterator[Any]:
        yield SimpleNamespace(conn=self)

    async def execute(self, query: Any) -> None:
        self.statements.append(str(query))


async def test_test_schema_cleanup_is_restrictive() -> None:
    db = _RecordingCleanupDb()
    await _drop_test_schema(db)  # type: ignore[arg-type]

    assert "DROP SCHEMA IF EXISTS" in db.statements[-1]
    assert "agent_system_test" in db.statements[-1]
    assert "RESTRICT" in db.statements[-1]
    assert all("agent_system_test" in statement for statement in db.statements)
    assert all("CASCADE" not in statement.upper() for statement in db.statements)


def test_application_dsn_resolution_uses_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert _resolve_application_dsn() is None

    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost:5432/app")
    assert _resolve_application_dsn() == "postgresql://test:test@localhost:5432/app"


def _schema_query(db: PostgresDatabase, query: str) -> sql.Composed:
    """Qualify test-only direct SQL with the fixture's isolated schema."""
    return sql.SQL(query).format(schema=sql.Identifier(db.schema))


async def _drop_test_schema(db: PostgresDatabase) -> None:
    """Drop only known test-schema objects; refuse dependencies or unknown objects."""
    async with db.unit_of_work() as uow:
        for table in _TEST_SCHEMA_TABLES:
            await uow.conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(db.schema, table))
            )
        await uow.conn.execute(
            sql.SQL("DROP FUNCTION IF EXISTS {}()").format(
                sql.Identifier(db.schema, "prevent_audit_mutation")
            )
        )
        await uow.conn.execute(
            sql.SQL("DROP SEQUENCE IF EXISTS {}").format(
                sql.Identifier(db.schema, "fencing_token_seq")
            )
        )
        await uow.conn.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} RESTRICT").format(sql.Identifier(db.schema))
        )


@pytest_asyncio.fixture
async def pg_db() -> AsyncIterator[PostgresDatabase]:
    """Isolated PostgreSQL test fixture guarded by mandatory environment & schema checks."""
    dsn = _resolve_test_dsn()
    if not dsn:
        pytest.skip(
            "NEXUS_TEST_DATABASE_URL is not set; skipping live PostgreSQL integration test."
        )

    test_schema = os.environ.get("NEXUS_TEST_SCHEMA", "agent_system_test").strip()
    env_name = os.environ.get("ENVIRONMENT", "development").strip()
    allow_cleanup = (
        os.environ.get("NEXUS_ALLOW_DESTRUCTIVE_TEST_CLEANUP", "").strip().lower() == "true"
    )
    blocked_hosts = tuple(
        h.strip()
        for h in os.environ.get("NEXUS_BLOCKED_PROD_HOSTS", "").split(",")
        if h.strip()
    )
    allowed_hosts = tuple(
        h.strip()
        for h in os.environ.get("NEXUS_TEST_ALLOWED_HOSTS", "").split(",")
        if h.strip()
    )
    allowed_dbs = tuple(
        d.strip()
        for d in os.environ.get("NEXUS_TEST_ALLOWED_DB_NAMES", "").split(",")
        if d.strip()
    )

    blocked_refs = tuple(
        r.strip()
        for r in os.environ.get("NEXUS_BLOCKED_PROD_PROJECT_REFS", "").split(",")
        if r.strip()
    )
    app_dsn = _resolve_application_dsn()
    safe_schema = validate_isolated_test_target(
        dsn=dsn,
        schema=test_schema,
        environment=env_name,
        allow_destructive_cleanup=allow_cleanup,
        blocked_hosts=blocked_hosts,
        allowed_hosts=allowed_hosts,
        allowed_db_names=allowed_dbs,
        app_dsn=app_dsn,
        blocked_project_refs=blocked_refs,
        require_app_dsn=True,
    )

    settings = Settings(
        _env_file=None,
        environment="development",
        persistence_backend="postgres",
        agent_db_schema=safe_schema,
        database_url=SecretStr(dsn),
        database_pool_min_size=1,
        database_pool_max_size=5,
        database_prepare_threshold=None,
    )
    db = PostgresDatabase(settings)
    ddl_sql = render_milestone1_migration_sql(migration_path=_MIGRATION_PATH, schema=safe_schema)
    opened = False
    try:
        await db.open()
        opened = True
        await _drop_test_schema(db)
        async with db.unit_of_work() as uow:
            await uow.conn.execute(ddl_sql)
        yield db
    finally:
        try:
            if opened:
                await _drop_test_schema(db)
        finally:
            await db.close()


class TestMilestone1ContractsAndMigration:
    def test_migration_schema_consistency_and_security_invariants(self) -> None:
        assert _MIGRATION_PATH.exists()
        sql = _MIGRATION_PATH.read_text(encoding="utf-8")
        for required in (
            "CREATE SCHEMA IF NOT EXISTS agent_system",
            "CREATE SEQUENCE IF NOT EXISTS agent_system.fencing_token_seq",
            "agent_system.agent_tasks",
            "agent_system.task_execution_states",
            "agent_system.task_outbox",
            "agent_system.action_proposals",
            "agent_system.approval_requests",
            "agent_system.approval_decisions",
            "agent_system.action_executions",
            "agent_system.verification_records",
            "agent_system.audit_logs",
            "CHECK (is_mock = TRUE)",
            "CHECK (execution_mode = 'mock_adapter')",
            "trg_audit_logs_append_only",
        ):
            assert required in sql
        assert "user_jwt" not in sql.lower()
        assert "raw_jwt" not in sql.lower()

    def test_postgres_database_requires_dsn_and_adapters_match_protocols(self) -> None:
        with pytest.raises(ValueError, match="database_url"):
            PostgresDatabase(
                Settings(
                    _env_file=None,
                    persistence_backend="postgres",
                    database_url=SecretStr(""),
                )
            )

        db = PostgresDatabase(
            Settings(
                _env_file=None,
                persistence_backend="postgres",
                agent_db_schema="agent_system_test",
                database_url=SecretStr("postgresql://user:pass@127.0.0.1:59999/nonexistent"),
            )
        )
        assert db.schema == "agent_system_test"
        assert db.prepare_threshold is None
        assert hasattr(PostgresTaskRepository(db), "create_task")
        assert hasattr(PostgresTaskRepository(db), "claim_next_task")
        assert hasattr(PostgresApprovalRepository(db), "update_approval")
        assert hasattr(PostgresExecutionRepository(db), "save")
        assert hasattr(PostgresVerificationRepository(db), "get_by_execution_id")
        assert hasattr(PostgresAuditRepository(db), "append_event")

    def test_environment_safety_guards_reject_production_and_unapproved_targets(self) -> None:
        # Invalid and reserved schemas rejected
        for bad_schema in ("public", "auth", "storage", "agent_system; DROP TABLE x", "BadSchema"):
            with pytest.raises(ValueError):
                validate_safe_schema_name(bad_schema)

        # Production environment rejected
        with pytest.raises(TestEnvironmentSafetyError, match="production"):
            validate_isolated_test_target(
                dsn="postgresql://u:p@staging-db.supabase.co:6543/postgres",
                schema="agent_system_test",
                environment="production",
                allow_destructive_cleanup=True,
            )

        # Missing destructive-cleanup opt-in rejected
        with pytest.raises(TestEnvironmentSafetyError, match="allow_destructive_cleanup"):
            validate_isolated_test_target(
                dsn="postgresql://u:p@staging-db.supabase.co:6543/postgres",
                schema="agent_system_test",
                environment="development",
                allow_destructive_cleanup=False,
            )

        # Production agent_system schema rejected for destructive tests
        with pytest.raises(TestEnvironmentSafetyError, match="agent_system_test"):
            validate_isolated_test_target(
                dsn="postgresql://u:p@staging-db.supabase.co:6543/postgres",
                schema="agent_system",
                environment="development",
                allow_destructive_cleanup=True,
            )

        # Known FinSight production host rejected
        with pytest.raises(TestEnvironmentSafetyError, match="blocked"):
            validate_isolated_test_target(
                dsn="postgresql://u:p@db.finsight-main.supabase.co:6543/postgres",
                schema="agent_system_test",
                environment="development",
                allow_destructive_cleanup=True,
                blocked_hosts=("db.finsight-main.supabase.co",),
            )

        # Production-labeled host or DB name rejected
        with pytest.raises(TestEnvironmentSafetyError, match="production-labeled"):
            validate_isolated_test_target(
                dsn="postgresql://u:p@db.prod-cluster.supabase.co:6543/postgres",
                schema="agent_system_test",
                environment="development",
                allow_destructive_cleanup=True,
            )

        # Unexpected host or DB name outside allowlists rejected
        with pytest.raises(TestEnvironmentSafetyError, match="allowlist"):
            validate_isolated_test_target(
                dsn="postgresql://u:p@unknown-host.supabase.co:6543/postgres",
                schema="agent_system_test",
                environment="development",
                allow_destructive_cleanup=True,
                allowed_hosts=("aws-0-ap-south-1.pooler.supabase.com",),
            )
        with pytest.raises(TestEnvironmentSafetyError, match="allowlist"):
            validate_isolated_test_target(
                dsn="postgresql://u.testproj123456:p@aws-0-ap-south-1.pooler.supabase.com:6543/other_db",
                schema="agent_system_test",
                environment="development",
                allow_destructive_cleanup=True,
                allowed_hosts=("aws-0-ap-south-1.pooler.supabase.com",),
                allowed_db_names=("postgres",),
            )

        # Valid isolated staging target succeeds & migration renderer targets isolated schema only
        approved_schema = validate_isolated_test_target(
            dsn="postgresql://u.testproj123456:p@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("db.finsight-main.supabase.co",),
            allowed_hosts=("aws-0-ap-south-1.pooler.supabase.com",),
            allowed_db_names=("postgres",),
        )
        assert approved_schema == "agent_system_test"
        rendered = render_milestone1_migration_sql(
            migration_path=_MIGRATION_PATH, schema="agent_system_test"
        )
        assert "CREATE SCHEMA IF NOT EXISTS agent_system_test;" in rendered
        assert "agent_system." not in rendered
        assert "public." not in rendered

    @pytest.mark.asyncio
    async def test_unreachable_database_fails_cleanly(self) -> None:
        db = PostgresDatabase(
            Settings(
                _env_file=None,
                persistence_backend="postgres",
                database_url=SecretStr(
                    "postgresql://user:pass@127.0.0.1:59999/nonexistent?connect_timeout=1"
                ),
            )
        )
        with pytest.raises(psycopg.Error):
            await db.open()
            try:
                await db.health_check()
            finally:
                await db.close()


class TestMilestone1PostgresIntegration:
    @pytest.mark.asyncio
    async def test_transaction_rollback_atomic_outbox_and_idempotency(
        self, pg_db: PostgresDatabase
    ) -> None:
        task_repo = PostgresTaskRepository(pg_db)
        user_a = uuid4()
        user_b = uuid4()

        # Rollback on error inside UnitOfWork leaves zero rows
        rogue_id = uuid4()
        with pytest.raises(RuntimeError, match="simulated failure"):
            async with pg_db.unit_of_work() as uow:
                await uow.conn.execute(
                    _schema_query(
                        pg_db,
                        """
                    INSERT INTO {schema}.agent_tasks (
                        task_id, owner_user_id, owner_role, query,
                        payload_fingerprint, status
                    )
                    VALUES (%s, %s, 'risk_analyst', 'q', 'fp', 'queued')
                    """,
                    ),
                    (rogue_id, user_a),
                )
                raise RuntimeError("simulated failure")
        assert await task_repo.get_task(rogue_id, actor_user_id=user_a) is None

        # Atomic task + outbox creation + idempotency
        t1, is_new1 = await task_repo.create_task(
            owner_user_id=user_a,
            owner_role="risk_analyst",
            query="Investigate velocity anomaly",
            idempotency_key="idem-pg-1",
        )
        assert is_new1 is True
        assert await task_repo.get_task(t1.task_id, actor_user_id=user_b) is None
        owner_view = await task_repo.get_task(t1.task_id, actor_user_id=user_a)
        assert owner_view is not None
        assert owner_view.owner_user_id == user_a
        assert (
            await task_repo.update_task(
                t1.task_id,
                actor_user_id=user_b,
                status=TaskStatus.CANCELLED,
            )
            is None
        )
        outbox = await task_repo.get_outbox_record(t1.task_id)
        assert outbox is not None
        assert outbox.status == "pending"

        t1_dup, is_new2 = await task_repo.create_task(
            owner_user_id=user_a,
            owner_role="risk_analyst",
            query="Investigate velocity anomaly",
            idempotency_key="idem-pg-1",
        )
        assert is_new2 is False
        assert t1_dup.task_id == t1.task_id

        # Same key, different payload -> 409
        with pytest.raises(AppError) as exc_409:
            await task_repo.create_task(
                owner_user_id=user_a,
                owner_role="risk_analyst",
                query="Different query payload",
                idempotency_key="idem-pg-1",
            )
        assert exc_409.value.status_code == 409

        # Cross-user same key allowed and isolated
        t_b, is_new_b = await task_repo.create_task(
            owner_user_id=user_b,
            owner_role="risk_analyst",
            query="Investigate velocity anomaly",
            idempotency_key="idem-pg-1",
        )
        assert is_new_b is True
        assert t_b.task_id != t1.task_id

    @pytest.mark.asyncio
    async def test_concurrent_claiming_monotonic_fencing_and_stale_token_rejection(
        self, pg_db: PostgresDatabase
    ) -> None:
        task_repo = PostgresTaskRepository(pg_db)
        user_a = uuid4()
        created_ids = set()
        for idx in range(3):
            rec, _ = await task_repo.create_task(
                owner_user_id=user_a,
                owner_role="risk_analyst",
                query=f"Task {idx}",
            )
            created_ids.add(rec.task_id)

        claims = await asyncio.gather(
            *[
                task_repo.claim_next_task(worker_id=f"worker-{i}", lease_seconds=60)
                for i in range(6)
            ]
        )
        non_empty = [c for c in claims if c is not None]
        assert len(non_empty) == 3
        assert {c.task.task_id for c in non_empty} == created_ids
        tokens = [c.fencing_token for c in non_empty]
        assert len(set(tokens)) == 3
        assert sorted(tokens) == [1, 2, 3]

        # Simulate stale fencing token rejection & invalid state transition
        first = non_empty[0]
        with pytest.raises(InvalidStateTransitionError):
            await task_repo.complete_task_with_fencing(
                task_id=first.task.task_id,
                fencing_token=first.fencing_token,
                status=TaskStatus.QUEUED,
            )

        with pytest.raises(StaleFencingTokenError):
            await task_repo.complete_task_with_fencing(
                task_id=first.task.task_id,
                fencing_token=first.fencing_token + 999,
                status=TaskStatus.COMPLETED,
            )

        done = await task_repo.complete_task_with_fencing(
            task_id=first.task.task_id,
            fencing_token=first.fencing_token,
            status=TaskStatus.COMPLETED,
        )
        assert done.status == TaskStatus.COMPLETED

    @pytest.mark.asyncio
    async def test_approval_execution_verification_and_append_only_audit(
        self, pg_db: PostgresDatabase
    ) -> None:
        app_repo = PostgresApprovalRepository(pg_db)
        exec_repo = PostgresExecutionRepository(pg_db)
        verif_repo = PostgresVerificationRepository(pg_db)
        audit_repo = PostgresAuditRepository(pg_db)

        req_uid = uuid4()
        appr_uid = uuid4()
        params: dict[str, Any] = {
            "case_title": "PG test case",
            "severity": "high",
            "suspect_transaction_ids": ["txn-pg-1"],
        }
        p_hash = compute_canonical_payload_hash(
            action_type=ActionType.CREATE_FRAUD_CASE,
            target_resource_type=ResourceType.FRAUD_CASE.value,
            target_resource_id="case-pg-1",
            permitted_scope=DataScope.RISK_SCOPE,
            payload=params,
        )
        prop = ActionProposal(
            action_id=uuid4(),
            task_id=uuid4(),
            source_agent=AgentName.SHERLOCK,
            action_type=ActionType.CREATE_FRAUD_CASE,
            risk_tier=RiskTier.TIER_2_SENSITIVE,
            target_resource_type=ResourceType.FRAUD_CASE,
            target_resource_id="case-pg-1",
            proposed_parameters=params,
            description="PG test",
            expected_outcome="Mock created",
            potential_impact="None",
            business_justification="PG verification",
            supporting_evidence=["txn-pg-1"],
            verification_criteria=["mock_case_created"],
            confidence_score=0.9,
            requires_human_approval=True,
            permitted_scope=DataScope.RISK_SCOPE,
            requester_user_id=req_uid,
            requester_role=DashboardRole.RISK_ANALYST,
            idempotency_key=f"idem-pg-act-{uuid4()}",
            payload_hash=p_hash,
            created_at=_NOW,
            expires_at=_NOW + timedelta(hours=12),
            correlation_id="corr-pg-1",
            is_mock=True,
        )
        app_req = ApprovalRequest(
            approval_id=uuid4(),
            action_id=prop.action_id,
            task_id=prop.task_id,
            action_type=prop.action_type,
            risk_tier=prop.risk_tier,
            requester_user_id=req_uid,
            status=ApprovalStatus.PENDING_APPROVAL,
            requested_at=_NOW,
            expires_at=_NOW + timedelta(hours=12),
            payload_hash=p_hash,
            scope=DataScope.RISK_SCOPE,
            correlation_id="corr-pg-1",
            metadata=ApprovalMetadata(
                requester_role=DashboardRole.RISK_ANALYST,
                source_agent=AgentName.SHERLOCK,
                target_resource_type=ResourceType.FRAUD_CASE.value,
                target_resource_id="case-pg-1",
                is_mock=True,
            ),
        )
        await app_repo.create(prop, app_req)
        approved = app_req.model_copy(
            update={
                "status": ApprovalStatus.APPROVED,
                "approver_user_id": appr_uid,
                "approved_at": _NOW + timedelta(minutes=1),
                "metadata": app_req.metadata.model_copy(
                    update={"approver_role": DashboardRole.ADMIN}
                ),
            }
        )
        await app_repo.update_approval(prop.action_id, approved)
        loaded = await app_repo.get_by_action_id(prop.action_id)
        assert loaded is not None and loaded[1].status == ApprovalStatus.APPROVED

        outcome = ExecutionOutcome(
            execution_id=uuid4(),
            action_id=prop.action_id,
            approval_id=app_req.approval_id,
            action_type=prop.action_type,
            status=ExecutionStatus.COMPLETED,
            verification_status=VerificationStatus.VERIFIED,
            idempotency_key=prop.idempotency_key,
            payload_hash=p_hash,
            correlation_id="corr-pg-1",
            started_at=_NOW + timedelta(minutes=2),
            completed_at=_NOW + timedelta(minutes=2),
            is_mock=True,
        )
        await exec_repo.save(outcome)
        assert await exec_repo.get_by_action_id(prop.action_id) is not None

        verif = VerificationRecord(
            verification_id=uuid4(),
            action_id=prop.action_id,
            execution_id=outcome.execution_id,
            idempotency_key=prop.idempotency_key,
            payload_hash=p_hash,
            result=VerificationResult(
                verification_status=VerificationStatus.VERIFIED,
                checked_at=_NOW + timedelta(minutes=2),
                matched_criteria=["mock_case_created"],
                unmatched_criteria=[],
                details="Verified",
                is_mock=True,
            ),
        )
        await verif_repo.save(verif)
        await verif_repo.save(verif)  # Idempotent

        event = AuditEvent(
            request_id="corr-pg-1",
            event_type=AuditEventType.ACTION_VERIFIED,
            access_decision="ALLOW",
            reason_code="verified",
            user_id=req_uid,
            canonical_role="risk_analyst",
        )
        await audit_repo.append_event(event)
        events = await audit_repo.query_events(user_id=req_uid, limit=5)
        assert len(events) == 1

        # Append-only trigger blocks UPDATE/DELETE on audit_logs
        with pytest.raises(psycopg.errors.RaiseException):
            async with pg_db.unit_of_work() as uow:
                await uow.conn.execute(
                    _schema_query(
                        pg_db,
                        "DELETE FROM {schema}.audit_logs WHERE event_id = %s",
                    ),
                    (event.event_id,),
                )
