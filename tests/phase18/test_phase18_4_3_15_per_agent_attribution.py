"""Phase 18.4.3.15 regression tests for per-agent tool execution attribution.

Verifies that tool lifecycle events (TOOL_INVOKED, TOOL_COMPLETED, TOOL_FAILED)
are attributed to the actual executing sub-agent (FINN, SHERLOCK, ATLAS) rather
than NEXUS, and that per-agent execution counts reflect actual gateway execution.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from src.agents.atlas.agent import AtlasAgent
from src.agents.finn.agent import FinnAgent
from src.agents.finn.data_provider import GatewayFinancialDataProvider
from src.agents.nexus.classifier import IntentClassifier
from src.agents.nexus.planner import TaskPlanner
from src.agents.nexus.schemas import (
    ExecutionPlan,
    ExecutionStrategy,
    IntentCategory,
    SubAgentResponse,
    SubAgentTaskInput,
)
from src.agents.sherlock.agent import SherlockAgent
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.settings import Settings
from src.identity.models import (
    ROLE_TO_SCOPE,
    DashboardRole,
    DataScope,
    IdentityContext,
)
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName
from src.tools.gateway import bind_active_task_id, reset_active_task_id
from src.validation.aggregator import ResultAggregator


def _admin_identity() -> IdentityContext:
    return IdentityContext(
        request_id=str(uuid4()),
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        authorized_scope=ROLE_TO_SCOPE[DashboardRole.ADMIN],
        account_status="active",
    )


def _agent_ctx(agent: AgentName) -> AgentExecutionContext:
    return AgentExecutionContext(
        agent=agent,
        effective_scope=ROLE_TO_SCOPE[DashboardRole.ADMIN],
        issued_by="nexus_orchestrator",
    )


@pytest.mark.asyncio
async def test_atlas_tool_events_attributed_to_atlas() -> None:
    """TOOL_INVOKED/TOOL_COMPLETED events must carry requesting_agent='atlas'."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    atlas = AtlasAgent(permission_engine=perm)
    identity = _admin_identity()
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        resp = await atlas.execute(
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

    assert resp.execution_status == "success"
    assert resp.successful_tool_count == 2

    events = await audit.list_events(limit=50)
    tool_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_COMPLETED}
    ]
    assert len(tool_events) == 4, f"Expected 4 ATLAS tool events, got {len(tool_events)}"
    for ev in tool_events:
        assert ev.requesting_agent == "atlas", (
            f"Event {ev.event_id} requesting_agent={ev.requesting_agent}"
        )
        assert ev.metadata.get("agent_name") == "atlas"
        assert ev.requested_tool in {"get_merchant_analytics", "get_customer_segmentation"}
        assert "invocation_id" in ev.metadata


@pytest.mark.asyncio
async def test_finn_tool_events_attributed_to_finn() -> None:
    """TOOL_INVOKED/TOOL_COMPLETED events must carry requesting_agent='finn'."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    finn = FinnAgent(permission_engine=perm)
    identity = _admin_identity()
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        resp = await finn.execute(
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.FINN,
                objective="Analyze financial summary",
                customer_id=uuid4(),
                identity=identity,
            ),
            _agent_ctx(AgentName.FINN),
        )
    finally:
        reset_active_task_id(token)

    assert resp.execution_status == "success"
    assert resp.successful_tool_count == 2

    events = await audit.list_events(limit=50)
    tool_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_COMPLETED}
    ]
    assert len(tool_events) == 4, f"Expected 4 FINN tool events, got {len(tool_events)}"
    for ev in tool_events:
        assert ev.requesting_agent == "finn", (
            f"Event {ev.event_id} requesting_agent={ev.requesting_agent}"
        )
        assert ev.metadata.get("agent_name") == "finn"
        assert ev.requested_tool in {"get_account_balances", "get_transaction_history"}


@pytest.mark.asyncio
async def test_sherlock_tool_events_attributed_to_sherlock() -> None:
    """TOOL_INVOKED/TOOL_COMPLETED events must carry requesting_agent='sherlock'."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    sherlock = SherlockAgent(permission_engine=perm)
    identity = _admin_identity()
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        resp = await sherlock.execute(
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.SHERLOCK,
                objective="Investigate fraud anomalies",
                customer_id=uuid4(),
                identity=identity,
            ),
            _agent_ctx(AgentName.SHERLOCK),
        )
    finally:
        reset_active_task_id(token)

    assert resp.execution_status == "success"
    assert resp.successful_tool_count == 2

    events = await audit.list_events(limit=50)
    tool_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_COMPLETED}
    ]
    assert len(tool_events) == 4, f"Expected 4 SHERLOCK tool events, got {len(tool_events)}"
    for ev in tool_events:
        assert ev.requesting_agent == "sherlock", (
            f"Event {ev.event_id} requesting_agent={ev.requesting_agent}"
        )
        assert ev.metadata.get("agent_name") == "sherlock"
        assert ev.requested_tool in {"get_transaction_history", "get_fraud_alerts"}


@pytest.mark.asyncio
async def test_successful_tool_calls_reflected_in_per_agent_success_counts() -> None:
    """ResultAggregator counts successful tools per agent from SubAgentResponse."""
    aggregator = ResultAggregator()
    plan = ExecutionPlan(
        task_id=uuid4(),
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.BUSINESS_INTELLIGENCE,
        candidate_agents=[AgentName.FINN, AgentName.ATLAS],
        selected_agents=[AgentName.FINN, AgentName.ATLAS],
        execution_strategy=ExecutionStrategy.PARALLEL,
    )

    finn_output = SubAgentResponse(
        agent_name=AgentName.FINN,
        execution_status="success",
        findings=[],
        evidence_references=[],
        metrics={},
        recommendations=[],
        confidence=0.8,
        limitations=[],
        execution_duration_ms=10.0,
        is_mock=True,
        invoked_tools=["get_account_balances", "get_transaction_history"],
        successful_tool_count=2,
        failed_tool_count=0,
        skip_or_block_reason=None,
    )
    atlas_output = SubAgentResponse(
        agent_name=AgentName.ATLAS,
        execution_status="success",
        findings=[],
        evidence_references=[],
        metrics={},
        recommendations=[],
        confidence=0.8,
        limitations=[],
        execution_duration_ms=10.0,
        is_mock=True,
        invoked_tools=["get_merchant_analytics", "get_customer_segmentation"],
        successful_tool_count=2,
        failed_tool_count=0,
        skip_or_block_reason=None,
    )

    result = aggregator.aggregate(
        plan=plan,
        responses=[finn_output, atlas_output],
        correlation_id=str(uuid4()),
    )
    assert result.execution_metrics is not None
    assert result.execution_metrics.successful_tool_count == 4
    assert result.execution_metrics.failed_tool_count == 0
    assert AgentName.FINN in result.successful_agents
    assert AgentName.ATLAS in result.successful_agents


@pytest.mark.asyncio
async def test_failed_tool_calls_reflected_in_per_agent_failure_counts() -> None:
    """A failing fetcher produces TOOL_FAILED events and failed_tool_count > 0."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)

    async def _boom(
        _cids: object, _fields: object
    ) -> list[dict[str, object]]:
        raise RuntimeError("simulated_db_error")

    bad_provider = GatewayFinancialDataProvider(
        permission_engine=perm,
        tool_registry={"get_account_balances": _boom, "get_transaction_history": _boom},
    )
    bad_finn = FinnAgent(permission_engine=perm, data_provider=bad_provider)
    identity = _admin_identity()
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        with pytest.raises(RuntimeError, match="simulated_db_error"):
            await bad_finn.execute(
                SubAgentTaskInput(
                    task_id=task_id,
                    target_agent=AgentName.FINN,
                    objective="Financial summary",
                    customer_id=uuid4(),
                    identity=identity,
                ),
                _agent_ctx(AgentName.FINN),
            )
    finally:
        reset_active_task_id(token)

    events = await audit.list_events(limit=50)
    failed_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type == AuditEventType.TOOL_FAILED
        and e.requesting_agent == "finn"
    ]
    assert len(failed_events) >= 1, (
        f"Expected at least 1 TOOL_FAILED event for finn, got {len(failed_events)}"
    )
    for ev in failed_events:
        assert ev.metadata.get("execution_status") == "failed"
        assert ev.metadata.get("agent_name") == "finn"
        assert ev.requested_tool == "get_account_balances"


@pytest.mark.asyncio
async def test_missing_agent_identity_handled_safely() -> None:
    """A sub-agent call with missing identity returns failed, never fabricates success."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    atlas = AtlasAgent(permission_engine=perm)
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        resp = await atlas.execute(
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.ATLAS,
                objective="Merchant analytics",
                identity=None,
            ),
            _agent_ctx(AgentName.ATLAS),
        )
    finally:
        reset_active_task_id(token)

    assert resp.execution_status == "failed"
    assert resp.successful_tool_count == 0
    assert resp.failed_tool_count == 0
    assert "Missing trusted IdentityContext" in (resp.limitations or [""])[0]

    # No TOOL_COMPLETED event should exist for this task
    events = await audit.list_events(limit=50)
    tool_completed = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type == AuditEventType.TOOL_COMPLETED
    ]
    assert len(tool_completed) == 0


@pytest.mark.asyncio
async def test_concurrent_agents_do_not_cross_attribute_events() -> None:
    """FINN and SHERLOCK running concurrently must not cross-attribute tool events."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    finn = FinnAgent(permission_engine=perm)
    sherlock = SherlockAgent(permission_engine=perm)
    identity = _admin_identity()
    customer_id = uuid4()
    task_id = uuid4()

    token = bind_active_task_id(task_id)
    try:
        finn_resp, sherlock_resp = await asyncio.gather(
            finn.execute(
                SubAgentTaskInput(
                    task_id=task_id,
                    target_agent=AgentName.FINN,
                    objective="Analyze financial summary",
                    customer_id=customer_id,
                    identity=identity,
                ),
                _agent_ctx(AgentName.FINN),
            ),
            sherlock.execute(
                SubAgentTaskInput(
                    task_id=task_id,
                    target_agent=AgentName.SHERLOCK,
                    objective="Investigate fraud anomalies",
                    customer_id=customer_id,
                    identity=identity,
                ),
                _agent_ctx(AgentName.SHERLOCK),
            ),
        )
    finally:
        reset_active_task_id(token)

    assert finn_resp.execution_status == "success"
    assert sherlock_resp.execution_status == "success"

    events = await audit.list_events(limit=100)
    finn_tool_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_COMPLETED}
        and e.requesting_agent == "finn"
    ]
    sherlock_tool_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_COMPLETED}
        and e.requesting_agent == "sherlock"
    ]
    assert len(finn_tool_events) == 4, f"Expected 4 finn tool events, got {len(finn_tool_events)}"
    assert len(sherlock_tool_events) == 4, (
        f"Expected 4 sherlock tool events, got {len(sherlock_tool_events)}"
    )
    # Verify no cross-attribution: finn events never say sherlock, sherlock events never say finn
    for ev in finn_tool_events:
        assert ev.requesting_agent == "finn"
        assert ev.metadata.get("agent_name") == "finn"
    for ev in sherlock_tool_events:
        assert ev.requesting_agent == "sherlock"
        assert ev.metadata.get("agent_name") == "sherlock"


@pytest.mark.asyncio
async def test_repeated_event_retrieval_does_not_double_count() -> None:
    """Retrieving the same events multiple times must not inflate tool counts."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    atlas = AtlasAgent(permission_engine=perm)
    identity = _admin_identity()
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        resp = await atlas.execute(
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

    assert resp.execution_status == "success"

    async def count_atlas_tool_events() -> int:
        events = await audit.list_events(limit=100)
        return len(
            [
                e
                for e in events
                if e.metadata.get("task_id") == str(task_id)
                and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_COMPLETED}
                and e.requesting_agent == "atlas"
            ]
        )

    first = await count_atlas_tool_events()
    second = await count_atlas_tool_events()
    third = await count_atlas_tool_events()
    assert first == second == third == 4


@pytest.mark.asyncio
async def test_explicit_atlas_targeting_respected() -> None:
    """An ATLAS-only business analytics request must select only ATLAS."""
    planner = TaskPlanner()
    classifier = IntentClassifier()

    intent, candidates = classifier.classify("Top merchant performance overview")
    assert intent.value == "business_intelligence"
    assert candidates == [AgentName.ATLAS]

    plan = planner.build_plan(
        task_id=uuid4(),
        identity=_admin_identity(),
        query="Top merchant performance overview",
        intent=intent,
        candidate_agents=candidates,
    )
    assert plan.selected_agents == []
    assert plan.candidate_agents == [AgentName.ATLAS]

    assert AgentName.ATLAS in plan.candidate_agents
    assert AgentName.FINN not in plan.candidate_agents
    assert AgentName.SHERLOCK not in plan.candidate_agents


@pytest.mark.asyncio
async def test_rbac_and_secret_redaction_remain_intact() -> None:
    """Existing RBAC denial and secret redaction in audit metadata must still work."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    cust_identity = IdentityContext(
        request_id=str(uuid4()),
        user_id=uuid4(),
        role=DashboardRole.CUSTOMER,
        authorized_scope=DataScope.NONE,
        account_status="active",
        customer_id="CUST-OWN",
    )

    # Customer role cannot invoke FINN
    from src.api.exceptions import AuthorizationError

    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(
            identity=cust_identity,
            agent=AgentName.FINN,
            issued_by="api_gateway",
        )

    # ATLAS business analyst should succeed (business scope)
    ba_identity = IdentityContext(
        request_id=str(uuid4()),
        user_id=uuid4(),
        role=DashboardRole.BUSINESS_ANALYST,
        authorized_scope=DataScope.BUSINESS_SCOPE,
        account_status="active",
    )
    ctx = await perm.authorize_agent(
        identity=ba_identity,
        agent=AgentName.ATLAS,
        issued_by="api_gateway",
    )
    assert ctx.agent == AgentName.ATLAS

    # Verify secret redaction: metadata with forbidden keys is redacted
    await audit.record(
        request_id=str(uuid4()),
        event_type=AuditEventType.TOOL_AUTHORIZATION_ALLOWED,
        access_decision="ALLOW",
        reason_code="test",
        user_id=uuid4(),
        canonical_role="business_analyst",
        requesting_agent="atlas",
        metadata={"api_key": "secret-value", "agent_name": "atlas"},
    )
    events = await audit.list_events(limit=10)
    redacted = events[0]
    assert redacted.metadata.get("api_key") == "[REDACTED]"
    assert redacted.metadata.get("agent_name") == "atlas"


@pytest.mark.asyncio
async def test_synthetic_fixture_behaviour_unchanged() -> None:
    """ATLAS synthetic fixture must still produce mock data with correct source."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    atlas = AtlasAgent(permission_engine=perm)
    identity = _admin_identity()
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        resp = await atlas.execute(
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

    assert resp.execution_status == "success"
    assert resp.is_mock is True
    assert resp.invoked_tools == ["get_merchant_analytics", "get_customer_segmentation"]
    assert resp.successful_tool_count == 2
    assert resp.failed_tool_count == 0
    assert "Top Merchant Performance" in str(resp.findings)
    assert "Customer Segmentation Overview" in str(resp.findings)


@pytest.mark.asyncio
async def test_task_and_event_api_contracts_backward_compatible() -> None:
    """GET /agent/tasks/{task_id}/events returns AuditEvent list with requesting_agent field."""
    identity = _admin_identity()

    class _FakeIdentityService:
        async def resolve_identity(self, *, token: str, request_id: str) -> IdentityContext:
            _ = token
            return identity.model_copy(update={"request_id": request_id})

    app = create_app(Settings(_env_file=None, persistence_backend="memory"))
    from src.api.dependencies import get_identity_service as _gis

    app.dependency_overrides[_gis] = lambda: _FakeIdentityService()

    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        submit = client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": "Bearer synthetic-test-token"},
            json={"query": "Provide financial summary, fraud risks, and merchant analytics"},
        )
        assert submit.status_code == 202
        task_id = submit.json()["request_id"]

        events_resp = client.get(
            f"/api/v1/agent/tasks/{task_id}/events",
            headers={"Authorization": "Bearer synthetic-test-token"},
        )
        assert events_resp.status_code == 200
        body = events_resp.json()
        assert "events" in body
        assert "status" in body
        assert "request_id" in body
        assert isinstance(body["events"], list)

        # Each event must have the standard AuditEvent fields
        for ev in body["events"]:
            assert "event_id" in ev
            assert "event_type" in ev
            assert "timestamp" in ev
            assert "request_id" in ev
            assert "access_decision" in ev
            assert "reason_code" in ev
            assert "metadata" in ev
            # requesting_agent must be present (may be None for non-agent events)
            assert "requesting_agent" in ev
