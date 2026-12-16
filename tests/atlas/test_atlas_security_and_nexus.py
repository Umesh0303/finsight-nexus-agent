"""Security, permission, and NEXUS integration tests for Phase 6 ATLAS."""

from uuid import uuid4

import pytest
from src.agents.atlas.agent import AtlasAgent
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import SubAgentTaskInput
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName, TaskStatus


def _identity(role: DashboardRole, scope: DataScope) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id="req-atlas-sec",
        authorized_scope=scope,
    )


async def test_atlas_denies_risk_analyst_customer_and_invalid_context() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    atlas = AtlasAgent(permission_engine=engine)

    for role, scope in (
        (DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
        (DashboardRole.CUSTOMER, DataScope.NONE),
        (DashboardRole.UNASSIGNED, DataScope.NONE),
    ):
        with pytest.raises(AuthorizationError):
            await engine.authorize_agent(identity=_identity(role, scope), agent=AgentName.ATLAS)

    biz_id = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
    bad_ctx = AgentExecutionContext(
        agent=AgentName.FINN,
        effective_scope=DataScope.BUSINESS_SCOPE,
        issued_by="nexus_orchestrator",
    )
    with pytest.raises(AuthorizationError):
        await atlas.analyze(
            identity=biz_id,
            agent_ctx=bad_ctx,
            query="Compare merchant performance",
        )

    # Missing IdentityContext fails closed
    good_ctx = await engine.authorize_agent(identity=biz_id, agent=AgentName.ATLAS)
    resp = await atlas.execute(
        SubAgentTaskInput(task_id=uuid4(), target_agent=AgentName.ATLAS, objective="Merchants"),
        good_ctx,
    )
    assert resp.execution_status == "failed"


async def test_nexus_executes_default_synthetic_atlas_for_business_analyst() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    biz_id = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)

    status, plan, result, error = await orch.run_task(
        task_id=uuid4(),
        identity=biz_id,
        query="Compare merchant revenue and customer segmentation",
    )
    assert error is None
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert plan.selected_agents == [AgentName.ATLAS]
    assert result is not None
    assert result.contains_mock_data is True
    assert "atlas" in result.metrics
    # Independently verified synthetic merchant totals: 148500.00 + 64200.50 + 92300.75 = 305001.25
    assert result.metrics["atlas"]["total_merchant_volume"] == "305001.25"
    assert result.metrics["atlas"]["total_merchant_tx_count"] == "5480"


async def test_nexus_admin_runs_all_three_real_agents_end_to_end() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    admin_id = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)

    status, plan, result, error = await orch.run_task(
        task_id=uuid4(),
        identity=admin_id,
        query="Analyze customer spending, suspicious fraud alerts, and merchant performance",
        customer_id=uuid4(),
    )
    assert error is None
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert set(plan.selected_agents) == {AgentName.FINN, AgentName.SHERLOCK, AgentName.ATLAS}
    assert result is not None
    assert "finn" in result.metrics
    assert "sherlock" in result.metrics
    assert "atlas" in result.metrics
    assert result.contains_mock_data is True
