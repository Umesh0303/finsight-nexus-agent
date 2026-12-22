"""Phase 18.4.3.17 regression tests for task-specific event retrieval reliability."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from src.api.dependencies import get_identity_service
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.postgres_repos import PostgresAuditRepository
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, IdentityContext
from src.main import create_app


def _make_identity(role: DashboardRole, user_id: UUID | None = None) -> IdentityContext:
    return IdentityContext(
        request_id=str(uuid4()),
        user_id=user_id or uuid4(),
        role=role,
        authorized_scope=ROLE_TO_SCOPE[role],
        account_status="active",
    )


def _setup_app(identity: IdentityContext) -> tuple[Any, AuditService]:
    class _FakeIdentityService:
        async def resolve_identity(self, *, token: str, request_id: str) -> IdentityContext:
            _ = token
            return identity.model_copy(update={"request_id": request_id})

    app = create_app(Settings(_env_file=None, persistence_backend="memory"))
    app.dependency_overrides[get_identity_service] = lambda: _FakeIdentityService()
    return app, app.state.audit_service


@pytest.mark.asyncio
async def test_older_task_events_survive_beyond_200_unrelated_global_events() -> None:
    """Task events must remain retrievable even after 250 subsequent global events."""
    admin = _make_identity(DashboardRole.ADMIN)
    app, audit = _setup_app(admin)

    with TestClient(app) as client:
        sub = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer test-token"},
            json={"query": "Merchant analytics and customer segmentation"},
        )
        assert sub.status_code == 202
        target_task_id = sub.json()["request_id"]

        # Record 250 unrelated global events AFTER the target task finished
        other_task_id = uuid4()
        for i in range(250):
            await audit.record(
                request_id=str(uuid4()),
                event_type=AuditEventType.TOOL_COMPLETED,
                access_decision="ALLOW",
                reason_code=f"unrelated_{i}",
                user_id=admin.user_id,
                canonical_role="admin",
                metadata={"task_id": str(other_task_id)},
            )

        ev_resp = client.get(
            f"/api/v1/agent/tasks/{target_task_id}/events",
            headers={"Authorization": "Bearer test-token"},
        )
        assert ev_resp.status_code == 200
        events = ev_resp.json()["events"]
        assert len(events) >= 6
        assert all(ev["metadata"]["task_id"] == target_task_id for ev in events)
        event_types = [ev["event_type"] for ev in events]
        assert event_types[0] == "task_submitted"
        assert "tool_invoked" in event_types
        assert "tool_completed" in event_types
        assert event_types[-1] == "task_completed"


@pytest.mark.asyncio
async def test_chronological_ordering_and_pagination_for_task_events() -> None:
    """Task events must be returned in chronological order and support limit/offset."""
    ba = _make_identity(DashboardRole.BUSINESS_ANALYST)
    app, audit = _setup_app(ba)

    with TestClient(app) as client:
        record = await app.state.task_repository.create_task(
            owner_user_id=ba.user_id,
            owner_role=ba.role.value,
            query="Merchant performance",
        )
        task_id = record[0].task_id

        for idx in range(7):
            await audit.record(
                request_id=str(uuid4()),
                event_type=AuditEventType.TOOL_COMPLETED,
                access_decision="ALLOW",
                reason_code=f"step_{idx}",
                user_id=ba.user_id,
                canonical_role=ba.role.value,
                metadata={"task_id": str(task_id)},
            )

        page1 = client.get(
            f"/api/v1/agent/tasks/{task_id}/events?limit=3&offset=0",
            headers={"Authorization": "Bearer test-token"},
        )
        page2 = client.get(
            f"/api/v1/agent/tasks/{task_id}/events?limit=3&offset=3",
            headers={"Authorization": "Bearer test-token"},
        )
        page3 = client.get(
            f"/api/v1/agent/tasks/{task_id}/events?limit=3&offset=6",
            headers={"Authorization": "Bearer test-token"},
        )
        assert page1.status_code == 200
        assert page2.status_code == 200
        assert page3.status_code == 200

        reasons = [
            e["reason_code"]
            for resp in (page1, page2, page3)
            for e in resp.json()["events"]
        ]
        assert reasons == [f"step_{i}" for i in range(7)]


@pytest.mark.asyncio
async def test_task_and_user_isolation_empty_history_and_rbac() -> None:
    """Verify cross-task/cross-user isolation, empty history, and RBAC denial."""
    user_a = _make_identity(DashboardRole.BUSINESS_ANALYST)
    user_b = _make_identity(DashboardRole.BUSINESS_ANALYST)
    risk = _make_identity(DashboardRole.RISK_ANALYST)

    active_identity = user_a

    class _DynamicIdentityService:
        async def resolve_identity(self, *, token: str, request_id: str) -> IdentityContext:
            _ = token
            return active_identity.model_copy(update={"request_id": request_id})

    app = create_app(Settings(_env_file=None, persistence_backend="memory"))
    app.dependency_overrides[get_identity_service] = lambda: _DynamicIdentityService()

    with TestClient(app) as client:
        rec_a, _ = await app.state.task_repository.create_task(
            owner_user_id=user_a.user_id,
            owner_role=user_a.role.value,
            query="Merchant analytics A",
        )
        rec_empty, _ = await app.state.task_repository.create_task(
            owner_user_id=user_a.user_id,
            owner_role=user_a.role.value,
            query="Merchant analytics empty",
        )

        await app.state.audit_service.record(
            request_id=str(uuid4()),
            event_type=AuditEventType.TASK_SUBMITTED,
            access_decision="ALLOW",
            reason_code="task_submitted",
            user_id=user_a.user_id,
            canonical_role=user_a.role.value,
            metadata={"task_id": str(rec_a.task_id)},
        )

        # Empty task history returns 200 with []
        empty_resp = client.get(
            f"/api/v1/agent/tasks/{rec_empty.task_id}/events",
            headers={"Authorization": "Bearer test-token"},
        )
        assert empty_resp.status_code == 200
        assert empty_resp.json()["events"] == []

        # User B cannot read User A's task events
        active_identity = user_b
        cross_user = client.get(
            f"/api/v1/agent/tasks/{rec_a.task_id}/events",
            headers={"Authorization": "Bearer test-token"},
        )
        assert cross_user.status_code in {403, 404}

        # RISK_ANALYST is denied at RBAC boundary
        active_identity = risk
        rbac_resp = client.get(
            f"/api/v1/agent/tasks/{rec_a.task_id}/events",
            headers={"Authorization": "Bearer test-token"},
        )
        assert rbac_resp.status_code == 403


@pytest.mark.asyncio
async def test_postgres_audit_repository_query_events_passes_task_id_and_pagination() -> None:
    """Verify PostgresAuditRepository filters by task_id in SQL with ASC/LIMIT/OFFSET."""
    captured: dict[str, Any] = {}
    task_id = uuid4()
    user_id = uuid4()
    now = datetime.now(UTC)

    class _FakeCursor:
        async def fetchall(self) -> list[dict[str, Any]]:
            return [
                {
                    "event_id": uuid4(),
                    "request_id": uuid4(),
                    "event_type": "task_submitted",
                    "access_decision": "ALLOW",
                    "reason_code": "task_submitted",
                    "user_id": user_id,
                    "canonical_role": "admin",
                    "requesting_agent": None,
                    "requested_tool": None,
                    "metadata_json": {"task_id": str(task_id)},
                    "created_at": now,
                }
            ]

    class _FakeConn:
        async def execute(self, sql: str, params: tuple[Any, ...]) -> _FakeCursor:
            captured["sql"] = sql
            captured["params"] = params
            return _FakeCursor()

    class _FakeUOW:
        conn = _FakeConn()

    class _FakeDB:
        schema = "agent_system"

        @asynccontextmanager
        async def unit_of_work(self) -> AsyncIterator[_FakeUOW]:
            yield _FakeUOW()

    repo = PostgresAuditRepository(_FakeDB())  # type: ignore[arg-type]
    rows = await repo.query_events(
        user_id=user_id,
        task_id=task_id,
        limit=25,
        offset=10,
        ascending=True,
    )

    sql_text = str(captured["sql"])
    assert len(rows) == 1
    assert "metadata_json->>'task_id' = %s::text" in sql_text
    assert "ORDER BY created_at ASC" in sql_text
    assert "LIMIT %s OFFSET %s" in sql_text
    assert captured["params"][-4:] == (str(task_id), str(task_id), 25, 10)
