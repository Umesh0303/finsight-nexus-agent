"""Phase 21.1 regression tests for PostgresTaskRepository and PostgresAuditRepository."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr
from src.audit.models import AuditEvent, AuditEventType
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase
from src.data_access.postgres_repos import PostgresAuditRepository, PostgresTaskRepository
from src.identity.models import DashboardRole, DataScope
from src.schemas.tasks import TaskStatus


class _RecordingConn:
    def __init__(self, *, rows: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.lifecycle: list[str] = []
        self._rows = rows or []

    async def execute(self, query: Any, params: Any = None) -> _RecordingConn:
        self.calls.append((str(query), params))
        return self

    async def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    async def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)

    async def commit(self) -> None:
        self.lifecycle.append("commit")

    async def rollback(self) -> None:
        self.lifecycle.append("rollback")


def _make_db(role: str, conn: _RecordingConn) -> PostgresDatabase:
    settings = Settings(
        _env_file=None,
        database_url=SecretStr("postgresql://nexus_api_login:pw@h:5432/db"),
        worker_database_url=SecretStr("postgresql://nexus_worker_login:pw2@h:5432/db"),
    )
    db = PostgresDatabase(settings, role=role)  # type: ignore[arg-type]

    class _Pool:
        @asynccontextmanager
        async def connection(self) -> Any:
            yield conn

    db._pool = _Pool()  # type: ignore[assignment]
    return db


@pytest.mark.asyncio
async def test_api_task_create_and_get_propagate_actor_context() -> None:
    uid = uuid4()
    tid = uuid4()
    now = datetime.now(UTC)
    task_row = {
        "task_id": tid,
        "owner_user_id": uid,
        "owner_role": "risk_analyst",
        "query": "Investigate fraud alerts",
        "customer_id": "CUST00001234",
        "idempotency_key": None,
        "payload_fingerprint": "fp",
        "status": TaskStatus.QUEUED.value,
        "selected_agents": [],
        "plan_json": None,
        "result_json": None,
        "error": None,
        "created_at": now,
        "updated_at": now,
    }
    conn = _RecordingConn(rows=[task_row])
    db = _make_db("api", conn)
    repo = PostgresTaskRepository(db)

    await repo.create_task(
        owner_user_id=uid,
        owner_role="RISK_FRAUD_ANALYST",
        query="Investigate fraud alerts",
        customer_id="CUST00001234",
    )
    nexus_sets = [c for c in conn.calls if "nexus.actor_user_id" in c[0]]
    assert len(nexus_sets) == 1
    assert nexus_sets[0][1] == (str(uid), "risk_analyst", "", "CUST00001234", "false")

    conn.calls.clear()
    fetched = await repo.get_task(
        tid,
        actor_user_id=uid,
        actor_role=DashboardRole.RISK_ANALYST,
        actor_scope=DataScope.RISK_SCOPE,
    )
    assert fetched is not None
    nexus_sets = [c for c in conn.calls if "nexus.actor_user_id" in c[0]]
    assert len(nexus_sets) == 1
    assert nexus_sets[0][1] == (str(uid), "risk_analyst", "risk_scope", "", "false")


@pytest.mark.asyncio
async def test_api_cannot_impersonate_worker_context() -> None:
    conn = _RecordingConn()
    db = _make_db("api", conn)
    repo = PostgresTaskRepository(db)

    with pytest.raises(PermissionError, match="cannot assume worker actor context"):
        await repo.claim_next_task(worker_id="spoof-worker")

    with pytest.raises(PermissionError, match="cannot assume worker actor context"):
        async with db.unit_of_work(is_worker=True):
            pass


@pytest.mark.asyncio
async def test_worker_operations_use_worker_context() -> None:
    conn = _RecordingConn(rows=[])
    db = _make_db("worker", conn)
    repo = PostgresTaskRepository(db)

    claimed = await repo.claim_next_task(worker_id="worker-1")
    assert claimed is None
    nexus_sets = [c for c in conn.calls if "nexus.actor_user_id" in c[0]]
    assert len(nexus_sets) == 1
    assert nexus_sets[0][1] == ("", "", "", "", "true")


@pytest.mark.asyncio
async def test_audit_repo_writes_and_queries_with_actor_context() -> None:
    uid = uuid4()
    conn = _RecordingConn(rows=[])
    api_db = _make_db("api", conn)
    audit_repo = PostgresAuditRepository(api_db)

    event = AuditEvent(
        request_id="req-1",
        event_type=AuditEventType.TASK_SUBMITTED,
        access_decision="ALLOW",
        reason_code="task_submitted",
        user_id=uid,
        canonical_role="RISK_FRAUD_ANALYST",
    )
    await audit_repo.append_event(event)
    nexus_sets = [c for c in conn.calls if "nexus.actor_user_id" in c[0]]
    assert nexus_sets[0][1] == (str(uid), "risk_analyst", "", "", "false")

    conn.calls.clear()
    await audit_repo.query_events(user_id=uid)
    nexus_sets = [c for c in conn.calls if "nexus.actor_user_id" in c[0]]
    assert nexus_sets[0][1] == (str(uid), "admin", "", "", "false")


@pytest.mark.asyncio
async def test_invalid_role_rejected_and_rollback_clears_transaction() -> None:
    conn = _RecordingConn()
    db = _make_db("api", conn)
    repo = PostgresTaskRepository(db)

    with pytest.raises(ValueError):
        await repo.create_task(
            owner_user_id=uuid4(),
            owner_role="superuser",
            query="Malicious role",
        )

    with pytest.raises(RuntimeError, match="boom"):
        async with db.unit_of_work(actor_user_id=uuid4(), actor_role="admin"):
            raise RuntimeError("boom")
    assert conn.lifecycle == ["rollback"]


@pytest.mark.asyncio
async def test_reused_connection_does_not_leak_actor_context() -> None:
    conn = _RecordingConn()
    db = _make_db("api", conn)
    u1, u2 = uuid4(), uuid4()

    async with db.unit_of_work(actor_user_id=u1, actor_role="risk_analyst"):
        pass
    async with db.unit_of_work(actor_user_id=u2, actor_role="business_analyst"):
        pass

    nexus_sets = [c for c in conn.calls if "nexus.actor_user_id" in c[0]]
    assert len(nexus_sets) == 2
    assert "true" in nexus_sets[0][0]
    assert nexus_sets[0][1][0] == str(u1)
    assert nexus_sets[1][1][0] == str(u2)
    assert conn.lifecycle == ["commit", "commit"]
