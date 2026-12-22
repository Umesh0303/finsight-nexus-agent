"""Tests for NEXUS orchestrator execution trace and distinct /events vs /result endpoints."""

from __future__ import annotations

from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from src.api.dependencies import get_identity_service
from src.config.settings import Settings
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, IdentityContext
from src.identity.resolver import IdentityService
from src.main import create_app


def _identity(*, user_id: UUID, role: DashboardRole) -> IdentityContext:
    return IdentityContext(
        user_id=user_id,
        role=role,
        account_status="active",
        request_id=f"req-{uuid4()}",
        authorized_scope=ROLE_TO_SCOPE[role],
    )


class _StubIdentityService(IdentityService):
    def __init__(self, identity: IdentityContext) -> None:
        self.identity = identity

    async def resolve_identity(self, *, token: str, request_id: str) -> IdentityContext:
        return self.identity.model_copy(update={"request_id": request_id})


def test_orchestrator_trace_and_distinct_events_vs_result_endpoints() -> None:
    app = create_app(Settings(_env_file=None, persistence_backend="memory"))
    admin_id = uuid4()
    stub_auth = _StubIdentityService(_identity(user_id=admin_id, role=DashboardRole.ADMIN))
    app.dependency_overrides[get_identity_service] = lambda: stub_auth

    with TestClient(app) as client:
        headers = {"Authorization": "Bearer synthetic-admin-token"}
        submit = client.post(
            "/api/v1/agent/tasks",
            headers=headers,
            json={
                "query": (
                    "Analyze monthly account balances, investigate fraud alerts, "
                    "and summarize merchant business revenue trends."
                ),
                "customer_id": str(uuid4()),
            },
        )
        assert submit.status_code == 202
        body = submit.json()
        task_id = body["request_id"]

        # Distinct URLs
        assert body["status_url"] == f"/api/v1/agent/tasks/{task_id}"
        assert body["events_url"] == f"/api/v1/agent/tasks/{task_id}/events"
        assert body["result_url"] == f"/api/v1/agent/tasks/{task_id}/result"

        # Existing result retrieval works and includes explicit NEXUS execution_trace
        result_resp = client.get(body["result_url"], headers=headers)
        assert result_resp.status_code == 200
        res = result_resp.json()

        assert res["execution_strategy"] == "parallel"
        assert set(res["selected_agents"]) == {"finn", "sherlock", "atlas"}
        assert set(res["successful_agents"]) == {"finn", "sherlock", "atlas"}
        assert "nexus" not in res["selected_agents"]
        assert "nexus" not in res["successful_agents"]

        trace = res["execution_trace"]
        assert trace is not None
        assert trace["orchestrator"] == "nexus"
        assert trace["orchestration_status"] == "completed"
        assert trace["execution_strategy"] == "parallel"
        assert set(trace["selected_sub_agents"]) == {"finn", "sherlock", "atlas"}
        assert set(trace["successful_agents"]) == {"finn", "sherlock", "atlas"}
        assert trace["failed_agents"] == []
        assert trace["started_at"] is not None
        assert trace["completed_at"] is not None
        assert trace["completed_at"] >= trace["started_at"]

        # Dedicated events endpoint returns task-scoped lifecycle events
        events_resp = client.get(body["events_url"], headers=headers)
        assert events_resp.status_code == 200
        ev_body = events_resp.json()
        assert ev_body["request_id"] == task_id
        assert ev_body["status"] == "completed"
        event_types = {ev["event_type"] for ev in ev_body["events"]}
        assert "task_submitted" in event_types
        assert "task_completed" in event_types


def test_unauthorized_user_cannot_access_other_users_task_or_events() -> None:
    app = create_app(Settings(_env_file=None, persistence_backend="memory"))
    owner_id = uuid4()
    other_id = uuid4()
    stub_auth = _StubIdentityService(
        _identity(user_id=owner_id, role=DashboardRole.BUSINESS_ANALYST)
    )
    app.dependency_overrides[get_identity_service] = lambda: stub_auth

    with TestClient(app) as client:
        headers = {"Authorization": "Bearer synthetic-token"}
        submit = client.post(
            "/api/v1/agent/tasks",
            headers=headers,
            json={"query": "Investigate suspicious fraud velocity"},
        )
        assert submit.status_code == 202
        task_id = submit.json()["request_id"]

        # Switch to another business_analyst user -> must be denied (404 task_not_found)
        stub_auth.identity = _identity(user_id=other_id, role=DashboardRole.BUSINESS_ANALYST)
        assert client.get(f"/api/v1/agent/tasks/{task_id}", headers=headers).status_code == 404
        assert (
            client.get(f"/api/v1/agent/tasks/{task_id}/events", headers=headers).status_code
            == 404
        )
        assert (
            client.get(f"/api/v1/agent/tasks/{task_id}/result", headers=headers).status_code
            == 404
        )

        # Switch to customer -> must be denied (403)
        stub_auth.identity = _identity(user_id=owner_id, role=DashboardRole.CUSTOMER)
        assert (
            client.get(f"/api/v1/agent/tasks/{task_id}/events", headers=headers).status_code
            == 403
        )
