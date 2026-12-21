"""Phase 13 isolated offline tests for M1 PostgreSQL persistence & M2 runtime DB security."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase, StaleFencingTokenError
from src.data_access.postgres_repos import PostgresTaskRepository
from src.data_access.test_safety import validate_safe_schema_name
from src.identity.models import DashboardRole, DataScope
from src.schemas.tasks import TaskStatus


class _FakeCursor:
    def __init__(self, row: dict[str, Any] | None = None) -> None:
        self._row = row

    async def fetchone(self) -> dict[str, Any] | None:
        return self._row


class _FakeAsyncConn:
    def __init__(self, *, current_user: str = "nexus_api_role") -> None:
        self.executed: list[tuple[str, Any]] = []
        self.committed = 0
        self.rolled_back = 0
        self.current_user = current_user

    async def execute(self, query: Any, params: Any = None) -> _FakeCursor:
        q_str = str(query)
        self.executed.append((q_str, params))
        if "SELECT current_user" in q_str:
            return _FakeCursor({"role_name": self.current_user})
        return _FakeCursor(None)

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled_back += 1


class _FakePool:
    def __init__(self, conn: _FakeAsyncConn) -> None:
        self._conn = conn

    @asynccontextmanager
    async def connection(self) -> Any:
        yield self._conn


@pytest.mark.asyncio
async def test_unit_of_work_commits_rolls_back_and_sets_local_actor_context() -> None:
    settings = Settings(
        _env_file=None,
        persistence_backend="postgres",
        database_url=SecretStr("postgresql://nexus_api:pass@127.0.0.1:5432/testdb"),
    )
    db = PostgresDatabase(settings, role="api")
    conn = _FakeAsyncConn()
    db._pool = _FakePool(conn)  # type: ignore[assignment]

    uid = uuid4()
    async with db.unit_of_work(
        actor_user_id=uid,
        actor_role=DashboardRole.RISK_ANALYST.value,
        actor_scope=DataScope.RISK_SCOPE.value,
    ) as uow:
        assert uow.schema == "agent_system"

    assert conn.committed == 1
    assert conn.rolled_back == 0
    assert any("set_config('nexus.actor_user_id'" in q for q, _ in conn.executed)
    assert any(
        params == (str(uid), "risk_analyst", "risk_scope", "", "false")
        for _, params in conn.executed
    )

    # Exception inside UOW must roll back cleanly
    conn2 = _FakeAsyncConn()
    db._pool = _FakePool(conn2)  # type: ignore[assignment]
    with pytest.raises(RuntimeError, match="boom"):
        async with db.unit_of_work():
            raise RuntimeError("boom")

    assert conn2.committed == 0
    assert conn2.rolled_back == 1


@pytest.mark.asyncio
async def test_verify_non_privileged_runtime_role_blocks_postgres() -> None:
    settings = Settings(
        _env_file=None,
        persistence_backend="postgres",
        database_url=SecretStr("postgresql://nexus_api:pass@127.0.0.1:5432/testdb"),
    )
    db = PostgresDatabase(settings, role="api")

    for forbidden in ("postgres", "supabase_admin"):
        db._pool = _FakePool(_FakeAsyncConn(current_user=forbidden))  # type: ignore[assignment]
        with pytest.raises(RuntimeError, match="prohibited"):
            await db.verify_non_privileged_runtime_role()

    db._pool = _FakePool(_FakeAsyncConn(current_user="nexus_api_role"))  # type: ignore[assignment]
    assert await db.verify_non_privileged_runtime_role() == "nexus_api_role"


@pytest.mark.asyncio
async def test_postgres_task_claim_skip_locked_and_fencing_conflict() -> None:
    task_id = uuid4()
    now = datetime.now(UTC)

    class _ClaimConn:
        def __init__(self) -> None:
            self.queries: list[str] = []

        async def execute(self, query: Any, params: Any = None) -> _FakeCursor:
            q_text = (
                query.as_string(None) if hasattr(query, "as_string") else str(query)
            ).replace('"', "")
            self.queries.append(q_text)
            if "FROM agent_system.task_execution_states" in q_text and "SKIP LOCKED" in q_text:
                return _FakeCursor({"task_id": task_id, "attempts": 0})
            if "nextval" in q_text:
                return _FakeCursor({"token": 42})
            if "UPDATE agent_system.agent_tasks" in q_text and "RETURNING *" in q_text:
                return _FakeCursor(
                    {
                        "task_id": task_id,
                        "owner_user_id": uuid4(),
                        "owner_role": "risk_analyst",
                        "query": "Investigate velocity",
                        "customer_id": None,
                        "idempotency_key": None,
                        "payload_fingerprint": "fp",
                        "status": TaskStatus.RUNNING.value,
                        "selected_agents": [],
                        "plan_json": None,
                        "result_json": None,
                        "error": None,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
            return _FakeCursor(None)

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            return None

    class _FakeDB:
        schema = "agent_system"

        def __init__(self, conn: Any) -> None:
            self._conn = conn

        @asynccontextmanager
        async def unit_of_work(self) -> Any:
            yield type("UOW", (), {"conn": self._conn, "allocate_fencing_token": _alloc})()

    claim_conn = _ClaimConn()

    async def _alloc(_self: Any) -> int:
        cur = await claim_conn.execute("SELECT nextval('agent_system.fencing_token_seq') AS token")
        row = await cur.fetchone()
        assert row is not None
        return int(row["token"])

    repo = PostgresTaskRepository(_FakeDB(claim_conn))  # type: ignore[arg-type]
    claimed = await repo.claim_next_task(worker_id="worker-1")
    assert claimed is not None
    assert claimed.fencing_token == 42
    assert any("FOR UPDATE OF s SKIP LOCKED" in q for q in claim_conn.queries)

    # Stale fencing token on complete_task_with_fencing must raise StaleFencingTokenError
    with pytest.raises(StaleFencingTokenError):
        await repo.complete_task_with_fencing(
            task_id=task_id,
            fencing_token=1,
            status=TaskStatus.COMPLETED,
        )


@pytest.mark.asyncio
async def test_database_connection_failure_fails_closed() -> None:
    settings = Settings(
        _env_file=None,
        persistence_backend="postgres",
        database_url=SecretStr("postgresql://nexus_api:pass@127.0.0.1:59999/testdb"),
        database_connect_timeout_seconds=1.0,
    )
    db = PostgresDatabase(settings, role="api")
    assert db.prepare_threshold is None

    class _FailingPool:
        @asynccontextmanager
        async def connection(self) -> Any:
            raise OSError("connection refused")
            yield  # pragma: no cover

    db._pool = _FailingPool()  # type: ignore[assignment]
    with pytest.raises(OSError, match="connection refused"):
        await db.health_check()


def test_m2_sql_migration_enforces_least_privilege_rls_and_security_definer_safety() -> None:
    sql_text = Path("migrations/0002_milestone2_runtime_roles_and_rls.sql").read_text(
        encoding="utf-8"
    )

    assert (
        "CREATE ROLE nexus_api_role NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;"
        in sql_text
    )
    assert (
        "CREATE ROLE nexus_worker_role NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;"
        in sql_text
    )
    assert "REVOKE ALL ON SCHEMA agent_system FROM PUBLIC;" in sql_text
    assert (
        "REVOKE ALL ON FUNCTION agent_system.read_user_profile_status(UUID) FROM PUBLIC;"
        in sql_text
    )
    assert "SET search_path = ''" in sql_text
    assert "SECURITY DEFINER" in sql_text

    tables = (
        "agent_tasks",
        "task_execution_states",
        "task_outbox",
        "action_proposals",
        "approval_requests",
        "approval_decisions",
        "action_executions",
        "verification_records",
        "audit_logs",
    )
    for table in tables:
        assert f"ALTER TABLE agent_system.{table} ENABLE ROW LEVEL SECURITY;" in sql_text
        assert f"ALTER TABLE agent_system.{table} FORCE ROW LEVEL SECURITY;" in sql_text

    # Must never modify public schema
    lower_sql = sql_text.lower()
    for forbidden in ("create table public.", "alter table public.", "drop table public."):
        assert forbidden not in lower_sql


def test_reserved_system_schemas_blocked() -> None:
    for schema in ("public", "auth", "storage", "pg_catalog"):
        with pytest.raises(ValueError, match="protected"):
            validate_safe_schema_name(schema)
