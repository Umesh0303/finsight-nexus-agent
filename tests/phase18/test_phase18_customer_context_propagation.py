"""Tests for end-to-end FINN customer_id propagation and API-boundary authorization."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from src.api.dependencies import get_identity_service
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.postgres_repos import PostgresTaskRepository, _row_to_task_record
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, IdentityContext
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.permissions.models import (
    AgentExecutionContext,
    CustomerDataRequest,
    ToolOperation,
)
from src.schemas.tasks import AgentName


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


@pytest.mark.parametrize(
    "customer_input",
    [
        "11111111-1111-1111-1111-111111111111",
        "CUST00018630",
        "CUST-1001",
    ],
)
def test_valid_authorized_customer_id_propagates_to_finn_tools(customer_input: str) -> None:
    """ADMIN supplying UUID or CUST* customer_id propagates it verbatim into FINN tools."""
    admin = _make_identity(DashboardRole.ADMIN)
    app, _audit = _setup_app(admin)

    with TestClient(app) as client:
        sub = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer test-token"},
            json={
                "query": "Analyze account balances and monthly spending summary",
                "customer_id": customer_input,
                "idempotency_key": f"idem-{customer_input}",
                "metadata": {},
            },
        )
        assert sub.status_code == 202
        task_id = sub.json()["request_id"]

        status_resp = client.get(
            f"/api/v1/agent/tasks/{task_id}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert status_resp.status_code == 200
        body = status_resp.json()
        assert body["status"] == "completed"
        assert "finn" in body["result"]["successful_agents"]
        assert body["result"]["execution_metrics"]["successful_tool_count"] == 2
        if customer_input.startswith("CUST"):
            stored = app.state.task_repository._tasks[UUID(task_id)]
            assert stored.customer_id == customer_input
            assert stored.plan is not None
            assert stored.plan.sub_tasks[0].customer_id == customer_input

        events_resp = client.get(
            f"/api/v1/agent/tasks/{task_id}/events",
            headers={"Authorization": "Bearer test-token"},
        )
        assert events_resp.status_code == 200
        events = events_resp.json()["events"]

        submitted = [e for e in events if e["event_type"] == "task_submitted"]
        assert len(submitted) == 1
        assert submitted[0]["metadata"]["has_customer_id"] is True
        assert customer_input not in str(submitted[0]["metadata"])

        finn_tools = {
            e["requested_tool"]
            for e in events
            if e["event_type"] == "tool_completed" and e["requesting_agent"] == "finn"
        }
        finn_tools = {
            e["requested_tool"]
            for e in events
            if e["event_type"] == "tool_completed" and e["requesting_agent"] == "finn"
        }
        assert finn_tools == {"get_account_balances", "get_transaction_history"}
        assert any(
            e.event_type == AuditEventType.DATA_ACCESS_APPROVED
            and e.requesting_agent == "finn"
            and e.customer_ref == customer_input
            for e in app.state.audit_service._repository._events
        )


def test_missing_customer_id_preserves_safe_finn_skip_and_atlas_execution() -> None:
    """Omitting customer_id skips FINN safely while non-FINN ATLAS continues working."""
    admin = _make_identity(DashboardRole.ADMIN)
    app, _ = _setup_app(admin)

    with TestClient(app) as client:
        sub = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer test-token"},
            json={"query": "Analyze account balances and merchant business performance"},
        )
        assert sub.status_code == 202
        task_id = sub.json()["request_id"]

        res = client.get(
            f"/api/v1/agent/tasks/{task_id}/result",
            headers={"Authorization": "Bearer test-token"},
        )
        assert res.status_code == 200
        result = res.json()
        assert "finn" in result["skipped_agents"]
        assert "atlas" in result["successful_agents"]

        events = client.get(
            f"/api/v1/agent/tasks/{task_id}/events",
            headers={"Authorization": "Bearer test-token"},
        ).json()["events"]
        assert any(
            e["event_type"] == "agent_skipped"
            and e["requesting_agent"] == "finn"
            and e["reason_code"] == "missing_customer_id"
            for e in events
        )


@pytest.mark.asyncio
async def test_unauthorized_customer_id_denied_for_finn_by_non_admin() -> None:
    """BUSINESS_ANALYST supplying customer_id for FINN cannot invoke FINN or access records."""
    ba = _make_identity(DashboardRole.BUSINESS_ANALYST)
    app, audit = _setup_app(ba)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer test-token"},
            json={
                "query": "Analyze account balances and monthly spending",
                "customer_id": "11111111-1111-1111-1111-111111111111",
            },
        )
        assert resp.status_code == 202
        task_id = resp.json()["request_id"]
        status_resp = client.get(
            f"/api/v1/agent/tasks/{task_id}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "rejected"

    events = await audit.list_events(user_id=ba.user_id, limit=20)
    assert any(
        e.event_type == AuditEventType.AGENT_INVOCATION_DENIED
        and e.requesting_agent == "finn"
        and e.access_decision == "DENY"
        for e in events
    )


@pytest.mark.parametrize(
    "bad_customer_id",
    [
        "",
        "   ",
        "not-a-valid-customer",
        "CUST-",
        "CUST00018630;DROP TABLE customers",
    ],
)
def test_invalid_customer_id_rejected_and_rbac_preserved(bad_customer_id: str) -> None:
    """Empty, whitespace, and malformed customer_ids return 422; RISK_ANALYST returns 403."""
    admin = _make_identity(DashboardRole.ADMIN)
    app_admin, _ = _setup_app(admin)
    with TestClient(app_admin) as client:
        bad = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer test-token"},
            json={"query": "Analyze account balances", "customer_id": bad_customer_id},
        )
        assert bad.status_code == 422

    customer = _make_identity(DashboardRole.CUSTOMER)
    app_customer, _ = _setup_app(customer)
    with TestClient(app_customer) as client:
        denied = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer test-token"},
            json={"query": "Investigate fraud alerts"},
        )
        assert denied.status_code == 403


def test_openapi_schema_accepts_string_and_uuid_customer_id() -> None:
    """OpenAPI schema for AgentTaskCreateRequest must allow string (CUST*) and UUID."""
    app, _ = _setup_app(_make_identity(DashboardRole.ADMIN))
    schema = app.openapi()["components"]["schemas"]["AgentTaskCreateRequest"]
    cust_prop = schema["properties"]["customer_id"]
    types = {item.get("type") for item in cust_prop.get("anyOf", [])}
    assert types == {"string", "null"}
    assert "CUST00018630" in cust_prop.get("description", "")


@pytest.mark.asyncio
async def test_authoritative_customer_lookup_rejects_nonexistent_and_allows_existing() -> None:
    """Authoritative customer_lookup allows CUST00018630 and rejects nonexistent IDs."""
    admin = _make_identity(DashboardRole.ADMIN)
    app, audit = _setup_app(admin)

    class _FakeCustomerLookup:
        async def customer_exists(self, *, customer_id: str, identity: IdentityContext) -> bool:
            _ = identity
            return customer_id == "CUST00018630"

    app.state.customer_lookup = _FakeCustomerLookup()

    with TestClient(app) as client:
        ok = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer test-token"},
            json={"query": "Analyze account balances", "customer_id": "CUST00018630"},
        )
        assert ok.status_code == 202

        missing = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer test-token"},
            json={"query": "Analyze account balances", "customer_id": "CUST99999999"},
        )
        assert missing.status_code == 403
        assert missing.json()["error_code"] == "customer_not_found_or_unauthorized"

    events = await audit.list_events(user_id=admin.user_id, limit=20)
    assert any(
        e.event_type == AuditEventType.INVALID_CUSTOMER_SCOPE
        and e.reason_code == "customer_not_found_or_unauthorized"
        and e.access_decision == "DENY"
        for e in events
    )


@pytest.mark.asyncio
async def test_cross_customer_scope_denied_for_cust_identifier() -> None:
    """PermissionEngine denies CUST00018630 when outside caller's scoped_customer_ids."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    admin = _make_identity(DashboardRole.ADMIN)
    ctx = AgentExecutionContext(
        agent=AgentName.FINN,
        effective_scope=ROLE_TO_SCOPE[DashboardRole.ADMIN],
        issued_by="nexus_orchestrator",
    )
    from src.api.exceptions import AuthorizationError

    with pytest.raises(AuthorizationError) as exc_info:
        await perm.authorize_data_request(
            identity=admin,
            agent_ctx=ctx,
            data_request=CustomerDataRequest(
                tool_name="get_account_balances",
                operation=ToolOperation.READ,
                customer_ids=("CUST00018630",),
                scoped_customer_ids=("CUST00000001",),
                requested_fields=("account_id", "balance"),
                purpose="Verify cross-customer scope denial",
            ),
        )
    assert exc_info.value.error_code == "cross_customer_access_denied"


@pytest.mark.asyncio
async def test_postgres_task_repository_and_migration_0006_support_cust_text_and_uuid() -> None:
    """PostgresTaskRepository and migration 0006 preserve both UUID and CUST* customer IDs."""
    captured: list[tuple[Any, ...]] = []
    now = datetime.now(UTC)
    legacy_uuid = uuid4()

    class _FakeCursor:
        def __init__(self, row: dict[str, Any] | None) -> None:
            self._row = row

        async def fetchone(self) -> dict[str, Any] | None:
            return self._row

    class _FakeConn:
        async def execute(self, sql: Any, params: tuple[Any, ...]) -> _FakeCursor:
            captured.append(params)
            if "INSERT INTO" in str(sql) and "agent_tasks" in str(sql):
                return _FakeCursor(
                    {
                        "task_id": params[0],
                        "owner_user_id": params[1],
                        "owner_role": params[2],
                        "query": params[3],
                        "customer_id": params[4],
                        "idempotency_key": params[5],
                        "payload_fingerprint": params[6],
                        "status": params[7],
                        "selected_agents": [],
                        "plan_json": None,
                        "result_json": None,
                        "error": None,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
            return _FakeCursor(None)

    class _FakeUOW:
        conn = _FakeConn()

    class _FakeDB:
        schema = "agent_system"

        @asynccontextmanager
        async def unit_of_work(self) -> AsyncIterator[_FakeUOW]:
            yield _FakeUOW()

    repo = PostgresTaskRepository(_FakeDB())  # type: ignore[arg-type]
    rec_cust, created = await repo.create_task(
        owner_user_id=uuid4(),
        owner_role="admin",
        query="Analyze account balances",
        customer_id="CUST00018630",
    )
    assert created is True
    assert rec_cust.customer_id == "CUST00018630"
    assert captured[0][4] == "CUST00018630"

    legacy_row = _row_to_task_record(
        {
            "task_id": uuid4(),
            "owner_user_id": uuid4(),
            "owner_role": "admin",
            "query": "Legacy task",
            "customer_id": legacy_uuid,
            "idempotency_key": None,
            "payload_fingerprint": "fp",
            "status": "completed",
            "selected_agents": [],
            "plan_json": None,
            "result_json": None,
            "error": None,
            "created_at": now,
            "updated_at": now,
        }
    )
    assert legacy_row.customer_id == legacy_uuid

    mig_sql = Path("migrations/0006_phase18_agent_tasks_customer_id_text.sql").read_text(
        encoding="utf-8"
    )
    assert "ALTER COLUMN customer_id TYPE TEXT" in mig_sql
    assert "USING customer_id::text" in mig_sql
    assert "data_type = 'uuid'" in mig_sql
