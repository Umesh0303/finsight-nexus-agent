"""Phase 18.4.3.2 tests for multi-agent execution status, tool telemetry, and lifecycle events."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from src.agents.atlas.agent import AtlasAgent
from src.agents.finn.agent import FinnAgent
from src.agents.finn.data_provider import GatewayFinancialDataProvider
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import SubAgentTaskInput
from src.agents.sherlock.agent import SherlockAgent
from src.api.dependencies import get_identity_service
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.settings import Settings
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope, IdentityContext
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, ToolOperation
from src.schemas.tasks import AgentName, TaskStatus
from src.tools.gateway import bind_active_task_id, reset_active_task_id


def _admin_identity() -> IdentityContext:
    return IdentityContext(
        request_id=str(uuid4()),
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        authorized_scope=ROLE_TO_SCOPE[DashboardRole.ADMIN],
        account_status="active",
    )


def _agent_ctx(
    agent: AgentName, scope: DataScope = ROLE_TO_SCOPE[DashboardRole.ADMIN]
) -> AgentExecutionContext:
    return AgentExecutionContext(
        agent=agent,
        effective_scope=scope,
        allowed_operations=(
            ToolOperation.READ,
            ToolOperation.ANALYZE,
            ToolOperation.AGGREGATE,
        ),
        issued_by="nexus_orchestrator",
    )


@pytest.mark.asyncio
async def test_finn_missing_and_authorized_synthetic_customer() -> None:
    """FINN skips without customer_id and invokes get_accounts/get_transactions when authorized."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    finn = FinnAgent(permission_engine=perm)
    identity = _admin_identity()
    ctx = _agent_ctx(AgentName.FINN)
    task_id = uuid4()

    # 1. Missing customer_id -> skipped (never success!)
    skipped = await finn.execute(
        SubAgentTaskInput(
            task_id=task_id,
            target_agent=AgentName.FINN,
            objective="Analyze financial summary",
            customer_id=None,
            identity=identity,
        ),
        ctx,
    )
    assert skipped.execution_status == "skipped"
    assert skipped.skip_or_block_reason == "missing_customer_id"
    assert skipped.successful_tool_count == 0
    assert skipped.invoked_tools == []

    # 2. Authorized synthetic customer -> success with tool telemetry + lifecycle events
    token = bind_active_task_id(task_id)
    try:
        completed = await finn.execute(
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.FINN,
                objective="Analyze financial summary",
                customer_id=uuid4(),
                identity=identity,
            ),
            ctx,
        )
    finally:
        reset_active_task_id(token)

    assert completed.execution_status == "success"
    assert completed.invoked_tools == ["get_account_balances", "get_transaction_history"]
    assert completed.successful_tool_count == 2
    events = await audit.list_events(limit=50)
    tool_events = [
        (e.event_type, e.metadata.get("tool_name"))
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_COMPLETED}
    ]
    assert (AuditEventType.TOOL_INVOKED, "get_account_balances") in tool_events
    assert (AuditEventType.TOOL_COMPLETED, "get_account_balances") in tool_events
    assert (AuditEventType.TOOL_INVOKED, "get_transaction_history") in tool_events
    assert (AuditEventType.TOOL_COMPLETED, "get_transaction_history") in tool_events


@pytest.mark.asyncio
async def test_sherlock_missing_and_authorized_synthetic_customer() -> None:
    """SHERLOCK skips without customer_id and invokes get_transactions/get_fraud_alerts."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    sherlock = SherlockAgent(permission_engine=perm)
    identity = _admin_identity()
    ctx = _agent_ctx(AgentName.SHERLOCK)
    task_id = uuid4()

    skipped = await sherlock.execute(
        SubAgentTaskInput(
            task_id=task_id,
            target_agent=AgentName.SHERLOCK,
            objective="Investigate fraud anomalies",
            customer_id=None,
            identity=identity,
        ),
        ctx,
    )
    assert skipped.execution_status == "skipped"
    assert skipped.skip_or_block_reason == "missing_customer_id"
    assert skipped.successful_tool_count == 0

    token = bind_active_task_id(task_id)
    try:
        completed = await sherlock.execute(
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.SHERLOCK,
                objective="Investigate fraud anomalies",
                customer_id=uuid4(),
                identity=identity,
            ),
            ctx,
        )
    finally:
        reset_active_task_id(token)

    assert completed.execution_status == "success"
    assert completed.invoked_tools == ["get_transaction_history", "get_fraud_alerts"]
    assert completed.successful_tool_count == 2


@pytest.mark.asyncio
async def test_unauthorized_customer_access_rejected() -> None:
    """Customer role cannot access another customer_id or invoke FINN."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    finn = FinnAgent(permission_engine=perm)
    cust_identity = IdentityContext(
        request_id=str(uuid4()),
        user_id=uuid4(),
        role=DashboardRole.CUSTOMER,
        authorized_scope=ROLE_TO_SCOPE[DashboardRole.CUSTOMER],
        account_status="active",
        customer_id="CUST-OWN",
    )
    resp = await finn.execute(
        SubAgentTaskInput(
            task_id=uuid4(),
            target_agent=AgentName.FINN,
            objective="Financial summary",
            customer_id=uuid4(),
            identity=cust_identity,
        ),
        _agent_ctx(AgentName.FINN, scope=ROLE_TO_SCOPE[DashboardRole.CUSTOMER]),
    )
    assert resp.execution_status == "blocked"
    assert resp.successful_tool_count == 0


@pytest.mark.asyncio
async def test_atlas_tool_invocation_and_tool_failure_event() -> None:
    """ATLAS records tool_invoked/tool_completed, and failing tools record tool_failed."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    atlas = AtlasAgent(permission_engine=perm)
    identity = _admin_identity()
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        ok = await atlas.execute(
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.ATLAS,
                objective="Merchant analytics and customer segmentation",
                identity=identity,
            ),
            _agent_ctx(AgentName.ATLAS),
        )
    finally:
        reset_active_task_id(token)

    assert ok.execution_status == "success"
    assert ok.is_mock is True
    assert ok.invoked_tools == ["get_merchant_analytics", "get_customer_segmentation"]
    assert ok.successful_tool_count == 2

    # Tool invocation failure emits TOOL_FAILED
    async def _boom(_cids: object, _fields: object) -> list[dict[str, object]]:
        raise RuntimeError("simulated_db_error")

    bad_provider = GatewayFinancialDataProvider(
        permission_engine=perm,
        tool_registry={"get_account_balances": _boom, "get_transaction_history": _boom},
    )
    bad_finn = FinnAgent(permission_engine=perm, data_provider=bad_provider)
    fail_task_id = uuid4()
    token2 = bind_active_task_id(fail_task_id)
    try:
        with pytest.raises(RuntimeError, match="simulated_db_error"):
            await bad_finn.execute(
                SubAgentTaskInput(
                    task_id=fail_task_id,
                    target_agent=AgentName.FINN,
                    objective="Financial summary",
                    customer_id=uuid4(),
                    identity=identity,
                ),
                _agent_ctx(AgentName.FINN),
            )
    finally:
        reset_active_task_id(token2)

    events = await audit.list_events(limit=50)
    assert any(
        e.event_type == AuditEventType.TOOL_FAILED
        and e.metadata.get("task_id") == str(fail_task_id)
        for e in events
    )


@pytest.mark.asyncio
async def test_partial_vs_full_completion_confidence_and_event_ordering() -> None:
    """Multi-domain without customer_id -> PARTIAL (0.80 confidence); with customer_id -> COMPLETED."""  # noqa: E501
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    orch = NexusOrchestrator(permission_engine=perm)
    identity = _admin_identity()
    query = (
        "Analyze monthly account balances, investigate fraud alerts, "
        "and summarize merchant business revenue trends."
    )

    # 1. Partial completion (customer_id=None -> FINN & SHERLOCK skipped, ATLAS succeeds)
    partial_task_id = uuid4()
    status_p, _plan_p, res_p, _err_p = await orch.run_task(
        task_id=partial_task_id,
        identity=identity,
        query=query,
        customer_id=None,
    )
    assert status_p == TaskStatus.PARTIAL
    assert res_p is not None
    assert res_p.successful_agents == [AgentName.ATLAS]
    assert set(res_p.skipped_agents) == {AgentName.FINN, AgentName.SHERLOCK}
    assert res_p.partial_success is True
    assert res_p.execution_metrics is not None
    assert res_p.execution_metrics.selected_agent_count == 3
    assert res_p.execution_metrics.completed_agent_count == 1
    assert res_p.execution_metrics.skipped_agent_count == 2
    assert res_p.execution_metrics.successful_tool_count == 2
    assert res_p.execution_metrics.agent_execution_success_rate == 0.333
    # Confidence reflects executed ATLAS (0.80), NOT diluted by unexecuted 0.0 agents!
    assert res_p.execution_metrics.finding_confidence == 0.8
    assert res_p.overall_confidence == 0.8

    # 2. Full completion (authorized synthetic customer_id supplied)
    full_task_id = uuid4()
    status_f, _plan_f, res_f, _err_f = await orch.run_task(
        task_id=full_task_id,
        identity=identity,
        query=query,
        customer_id=uuid4(),
    )
    assert status_f == TaskStatus.COMPLETED
    assert res_f is not None
    assert set(res_f.successful_agents) == {AgentName.FINN, AgentName.SHERLOCK, AgentName.ATLAS}
    assert res_f.skipped_agents == []
    assert res_f.partial_success is False
    assert res_f.execution_metrics is not None
    assert res_f.execution_metrics.completed_agent_count == 3
    assert res_f.execution_metrics.successful_tool_count == 6
    assert res_f.execution_metrics.agent_execution_success_rate == 1.0

    # Verify lifecycle event ordering for full_task_id (list_events returns newest-first)
    full_events = [
        e for e in await audit.list_events(limit=100) if e.metadata.get("task_id") == str(full_task_id)  # noqa: E501
    ]
    chronological_events = list(reversed(full_events))
    event_types = [e.event_type for e in chronological_events]
    assert AuditEventType.AGENT_STARTED in event_types
    assert AuditEventType.TOOL_INVOKED in event_types
    assert AuditEventType.TOOL_COMPLETED in event_types
    assert AuditEventType.AGENT_COMPLETED in event_types
    assert event_types.index(AuditEventType.AGENT_STARTED) < event_types.index(
        AuditEventType.TOOL_INVOKED
    )


def test_events_endpoint_and_frontend_status_mapping() -> None:
    """Verify /events endpoint returns agent/tool lifecycle events and frontend status mapping."""
    identity = _admin_identity()

    class _FakeIdentityService:
        async def resolve_identity(self, *, token: str, request_id: str) -> IdentityContext:
            _ = token
            return identity.model_copy(update={"request_id": request_id})

    app = create_app(Settings(_env_file=None, persistence_backend="memory"))
    app.dependency_overrides[get_identity_service] = lambda: _FakeIdentityService()

    with TestClient(app) as client:
        submit = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer synthetic-test-token"},
            json={"query": "Provide financial summary, fraud risks, and merchant analytics"},
        )
        assert submit.status_code == 202
        task_id = submit.json()["request_id"]

        status_resp = client.get(
            f"/api/v1/agent/tasks/{task_id}",
            headers={"Authorization": "Bearer synthetic-test-token"},
        )
        assert status_resp.status_code == 200
        body = status_resp.json()
        assert body["status"] == "partial"
        assert body["result"]["skipped_agents"] == ["finn", "sherlock"] or set(
            body["result"]["skipped_agents"]
        ) == {"finn", "sherlock"}
        assert body["result"]["execution_metrics"]["successful_tool_count"] == 2

        events_resp = client.get(
            f"/api/v1/agent/tasks/{task_id}/events",
            headers={"Authorization": "Bearer synthetic-test-token"},
        )
        assert events_resp.status_code == 200
        ev_types = {ev["event_type"] for ev in events_resp.json()["events"]}
        assert {"task_submitted", "agent_started", "agent_skipped", "tool_invoked", "tool_completed", "agent_completed", "task_completed"}.issubset(ev_types)  # noqa: E501
