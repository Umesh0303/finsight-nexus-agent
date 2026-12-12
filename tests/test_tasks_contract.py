"""Tests for async task lifecycle contracts and Phase 2 auth gating."""

from uuid import uuid4

from httpx import AsyncClient
from src.schemas.tasks import AgentName, TaskStatus


async def test_agent_roster_and_task_lifecycle_enums() -> None:
    assert {a.value for a in AgentName} == {"nexus", "finn", "sherlock", "atlas"}
    assert TaskStatus.AWAITING_APPROVAL.value == "awaiting_approval"
    assert TaskStatus.COMPLETED.value == "completed"


async def test_task_endpoints_require_auth_in_phase_2(client: AsyncClient) -> None:
    submit_resp = await client.post(
        "/api/v1/agent/tasks",
        json={"query": "Analyze customer cashflow trends for Q3"},
    )
    assert submit_resp.status_code == 401
    assert submit_resp.json()["error_code"] == "missing_bearer_token"

    task_id = uuid4()
    status_resp = await client.get(f"/api/v1/agent/tasks/{task_id}")
    assert status_resp.status_code == 401

    events_resp = await client.get(f"/api/v1/agent/tasks/{task_id}/events")
    assert events_resp.status_code == 401
