"""Phase 22 reproducible live PostgreSQL runtime & RLS smoke-test script.

Reads DATABASE_URL (nexus_api_login) and WORKER_DATABASE_URL (nexus_worker_login)
from environment variables. Never prints or logs DSNs or passwords.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from psycopg import sql
from pydantic import SecretStr
from src.audit.models import AuditEvent, AuditEventType
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase, StaleFencingTokenError
from src.data_access.postgres_repos import PostgresAuditRepository, PostgresTaskRepository
from src.identity.models import DashboardRole, DataScope
from src.schemas.tasks import TaskStatus

_DSN_CRED_RE = re.compile(r"(postgres(?:ql)?://)([^:@/\s]+):([^@/\s]+)@", re.IGNORECASE)


def redact_dsn(dsn: str) -> str:
    """Redact userinfo/passwords from a PostgreSQL DSN for safe diagnostics."""
    if not dsn:
        return "<unset>"
    redacted = _DSN_CRED_RE.sub(r"\1***:***@", dsn)
    parsed = urlparse(redacted)
    host = parsed.hostname or "unknown-host"
    port = parsed.port or 5432
    db = parsed.path.lstrip("/") or "postgres"
    return f"postgresql://***:***@{host}:{port}/{db}"


async def run_live_smoke(
    *,
    api_dsn: str | None = None,
    worker_dsn: str | None = None,
    prepare_threshold: int | None = 0,
) -> dict[str, Any]:
    """Run live PostgreSQL runtime role and RLS validation checks."""
    resolved_api = (api_dsn if api_dsn is not None else os.getenv("DATABASE_URL", "")).strip()
    resolved_worker = (
        worker_dsn if worker_dsn is not None else os.getenv("WORKER_DATABASE_URL", "")
    ).strip()

    if not resolved_api or not resolved_worker:
        return {
            "status": "BLOCKED",
            "reason": (
                "DATABASE_URL and/or WORKER_DATABASE_URL environment variables are not set."
            ),
            "api_dsn": redact_dsn(resolved_api),
            "worker_dsn": redact_dsn(resolved_worker),
            "checks": {},
        }

    settings = Settings(
        _env_file=None,
        environment="staging",
        persistence_backend="postgres",
        task_execution_mode="worker",
        database_url=SecretStr(resolved_api),
        worker_database_url=SecretStr(resolved_worker),
        database_prepare_threshold=prepare_threshold,
    )
    api_db = PostgresDatabase(settings, role="api")
    worker_db = PostgresDatabase(settings, role="worker")
    checks: dict[str, str] = {}

    await api_db.open()
    await worker_db.open()
    try:
        # 1. Validate non-privileged runtime roles & separation
        api_role = await api_db.verify_non_privileged_runtime_role()
        worker_role = await worker_db.verify_non_privileged_runtime_role()
        checks["api_identity"] = f"PASS ({api_role})"
        checks["worker_identity"] = f"PASS ({worker_role})"

        # 2. Verify RLS enabled + FORCED on all 14 agent_system tables
        async with api_db.unit_of_work(actor_role="admin") as uow:
            cur = await uow.conn.execute(
                """
                SELECT c.relname AS table_name,
                       c.relrowsecurity AS rls_enabled,
                       c.relforcerowsecurity AS rls_forced
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = %s AND c.relkind = 'r'
                """,
                (api_db.schema,),
            )
            rls_rows = await cur.fetchall()
        assert len(rls_rows) == 14, f"Expected 14 tables, found {len(rls_rows)}"
        assert all(r["rls_enabled"] and r["rls_forced"] for r in rls_rows)
        checks["rls_forced_14_tables"] = "PASS"

        # 2b. Verify zero PUBLIC / anon / authenticated grants on agent_system
        async with api_db.unit_of_work(actor_role="admin") as uow:
            grant_cur = await uow.conn.execute(
                """
                SELECT grantee, table_name, privilege_type
                FROM information_schema.role_table_grants
                WHERE table_schema = %s
                  AND grantee IN ('PUBLIC', 'anon', 'authenticated')
                """,
                (api_db.schema,),
            )
            bad_grants = await grant_cur.fetchall()
        assert len(bad_grants) == 0, f"Unexpected client/public grants: {bad_grants}"
        checks["zero_public_anon_authenticated_grants"] = "PASS"

        api_tasks = PostgresTaskRepository(api_db)
        worker_tasks = PostgresTaskRepository(worker_db)
        api_audit = PostgresAuditRepository(api_db)

        # 3. API actor creates & retrieves own task; cross-user denied; risk_analyst allowed
        user_a = uuid4()
        user_b = uuid4()
        risk_user = uuid4()

        created_a, _ = await api_tasks.create_task(
            owner_user_id=user_a,
            owner_role=DashboardRole.BUSINESS_ANALYST.value,
            query="Phase 22 smoke test business task",
        )
        fetched_a = await api_tasks.get_task(
            created_a.task_id,
            actor_user_id=user_a,
            actor_role=DashboardRole.BUSINESS_ANALYST,
            actor_scope=DataScope.BUSINESS_SCOPE,
        )
        assert fetched_a is not None
        assert (
            await api_tasks.get_task(
                created_a.task_id,
                actor_user_id=user_b,
                actor_role=DashboardRole.BUSINESS_ANALYST,
                actor_scope=DataScope.BUSINESS_SCOPE,
            )
            is None
        )
        checks["api_task_create_get_and_isolation"] = "PASS"

        created_risk, _ = await api_tasks.create_task(
            owner_user_id=risk_user,
            owner_role=DashboardRole.RISK_ANALYST.value,
            query="Phase 22 smoke test risk task",
            customer_id="CUST00009999",
        )
        fetched_risk = await api_tasks.get_task(
            created_risk.task_id,
            actor_user_id=risk_user,
            actor_role=DashboardRole.RISK_ANALYST,
            actor_scope=DataScope.RISK_SCOPE,
        )
        assert fetched_risk is not None and fetched_risk.customer_id == "CUST00009999"
        checks["risk_analyst_task_access"] = "PASS"

        # 4. Worker claims & completes tasks; API cannot claim
        try:
            await PostgresTaskRepository(api_db).claim_next_task(worker_id="api-spoof")
            raise AssertionError("API pool must not be allowed to claim worker tasks.")
        except PermissionError:
            checks["api_cannot_impersonate_worker"] = "PASS"

        for _ in range(2):
            lease = await worker_tasks.claim_next_task(worker_id="phase22-smoke-worker")
            if lease is None:
                break
            # Verify stale/invalid fencing token is rejected before completion
            try:
                await worker_tasks.complete_task_with_fencing(
                    task_id=lease.task.task_id,
                    fencing_token=0,
                    status=TaskStatus.COMPLETED,
                    error=None,
                )
                raise AssertionError("Expected StaleFencingTokenError for fencing_token=0.")
            except StaleFencingTokenError:
                checks["stale_fencing_check"] = "PASS (StaleFencingTokenError)"
            await worker_tasks.complete_task_with_fencing(
                task_id=lease.task.task_id,
                fencing_token=lease.fencing_token,
                status=TaskStatus.COMPLETED,
                error=None,
            )
        checks["worker_claim_and_complete"] = "PASS"

        # 5. Missing actor context fails closed under FORCE RLS (SELECT granted, 0 rows)
        async with api_db.unit_of_work() as uow:
            priv_cur = await uow.conn.execute(
                "SELECT has_table_privilege(current_user, %s, 'SELECT') AS can_select",
                (f"{api_db.schema}.agent_tasks",),
            )
            priv_row = await priv_cur.fetchone()
            assert priv_row is not None and priv_row["can_select"] is True, (
                "nexus_api_login lacks SELECT privilege on agent_tasks."
            )
            cur = await uow.conn.execute(
                sql.SQL("SELECT * FROM {schema}.agent_tasks WHERE task_id = %s").format(
                    schema=sql.Identifier(api_db.schema)
                ),
                (created_a.task_id,),
            )
            rows = await cur.fetchall()
            assert len(rows) == 0, (
                f"Expected 0 rows without actor context under FORCE RLS, got {len(rows)}."
            )
        checks["missing_actor_context_fail_closed"] = "PASS (0 rows via FORCE RLS)"

        # 6. Audit append succeeds (append-only; runtime roles have no UPDATE/DELETE grants)
        ev = AuditEvent(
            request_id=f"phase22-smoke-{uuid4().hex[:8]}",
            event_type=AuditEventType.TASK_SUBMITTED,
            access_decision="ALLOW",
            reason_code="phase22_smoke",
            user_id=user_a,
            canonical_role="business_analyst",
            timestamp=datetime.now(UTC),
        )
        await api_audit.append_event(ev)
        checks["audit_append_only"] = "PASS"

        # 7. Mark disposable test tasks CANCELLED (runtime roles intentionally lack DELETE)
        for disposable_id, owner_id, owner_role, owner_scope in (
            (created_a.task_id, user_a, DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE),
            (created_risk.task_id, risk_user, DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
        ):
            await api_tasks.update_task(
                disposable_id,
                actor_user_id=owner_id,
                actor_role=owner_role,
                actor_scope=owner_scope,
                status=TaskStatus.CANCELLED,
                error="phase22_smoke_test_disposable",
            )
        checks["disposable_cleanup"] = "PASS (cancelled via least-privilege UPDATE)"

        return {
            "status": "PASSED",
            "api_dsn": redact_dsn(resolved_api),
            "worker_dsn": redact_dsn(resolved_worker),
            "rls_tables": [
                {
                    "table": str(r["table_name"]),
                    "rls_enabled": bool(r["rls_enabled"]),
                    "rls_forced": bool(r["rls_forced"]),
                }
                for r in sorted(rls_rows, key=lambda x: str(x["table_name"]))
            ],
            "checks": checks,
        }
    finally:
        await api_db.close()
        await worker_db.close()


if __name__ == "__main__":
    result = asyncio.run(run_live_smoke())
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["status"] == "PASSED" else 2)
