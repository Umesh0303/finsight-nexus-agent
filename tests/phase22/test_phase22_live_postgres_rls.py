"""Phase 22 live PostgreSQL, RLS, and credential-redaction tests."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any

import pytest
from pydantic import SecretStr
from scripts.phase22_live_postgres_rls_smoke import redact_dsn, run_live_smoke
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase
from src.data_access.postgres_repos import PostgresTaskRepository


def test_redact_dsn_never_exposes_credentials() -> None:
    raw = (
        "postgresql://nexus_api_login:UltraSecretPass!99@"
        "aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
    )
    redacted = redact_dsn(raw)
    assert "UltraSecretPass!99" not in redacted
    assert "nexus_api_login" not in redacted
    assert "aws-0-ap-south-1.pooler.supabase.com:6543/postgres" in redacted


@pytest.mark.asyncio
async def test_live_smoke_reports_blocked_when_dsns_missing() -> None:
    res = await run_live_smoke(api_dsn="", worker_dsn="")
    assert res["status"] == "BLOCKED"
    assert res["api_dsn"] == "<unset>"
    assert res["worker_dsn"] == "<unset>"


@pytest.mark.asyncio
async def test_missing_actor_context_returns_zero_rows_and_api_cannot_claim_worker() -> None:
    """Verify unit_of_work without actor context sets no actor and API cannot claim tasks."""
    executed: list[tuple[str, Any]] = []

    class _FakeCursor:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        async def fetchone(self) -> dict[str, Any] | None:
            return self._rows[0] if self._rows else None

        async def fetchall(self) -> list[dict[str, Any]]:
            return list(self._rows)

    class _FakeConn:
        async def execute(self, query: Any, params: Any = None) -> _FakeCursor:
            q_str = str(query)
            executed.append((q_str, params))
            if "has_table_privilege" in q_str:
                return _FakeCursor([{"can_select": True}])
            return _FakeCursor([])

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            return None

    class _FakePool:
        @asynccontextmanager
        async def connection(self) -> Any:
            yield _FakeConn()

    settings = Settings(
        _env_file=None,
        database_url=SecretStr("postgresql://nexus_api_login:pw@h:5432/db"),
    )
    api_db = PostgresDatabase(settings, role="api")
    api_db._pool = _FakePool()  # type: ignore[assignment]

    # Missing actor context: no nexus.actor_* set, SELECT returns 0 rows
    async with api_db.unit_of_work() as uow:
        cur = await uow.conn.execute("SELECT * FROM agent_system.agent_tasks")
        assert await cur.fetchall() == []
    assert not any("nexus.actor_user_id" in q for q, _ in executed)

    # API pool cannot impersonate worker to claim tasks
    with pytest.raises(PermissionError, match="cannot assume worker actor context"):
        await PostgresTaskRepository(api_db).claim_next_task(worker_id="api-spoof")


@pytest.mark.asyncio
@pytest.mark.skipif(
    not (os.getenv("DATABASE_URL") and os.getenv("WORKER_DATABASE_URL")),
    reason="Live Supabase DATABASE_URL / WORKER_DATABASE_URL not configured in environment.",
)
async def test_live_supabase_rls_and_runtime_roles() -> None:
    res = await run_live_smoke()
    assert res["status"] == "PASSED", res
