"""Tests for Phase 7 multi-agent conflict detection, aggregation, and envelope dispatch."""

from uuid import uuid4

from src.agents.nexus.schemas import (
    ExecutionPlan,
    ExecutionStrategy,
    IntentCategory,
    SubAgentResponse,
)
from src.audit.service import AuditService
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.orchestration.execution_manager import ExecutionManager
from src.orchestration.protocol import AgentRequestEnvelope, AgentResponseEnvelope
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName
from src.validation.aggregator import ResultAggregator


def _plan(*agents: AgentName) -> ExecutionPlan:
    return ExecutionPlan(
        task_id=uuid4(),
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.MULTI_DOMAIN,
        candidate_agents=list(agents),
        selected_agents=list(agents),
        execution_strategy=ExecutionStrategy.PARALLEL,
    )


def test_aggregator_detects_metric_period_currency_and_source_conflicts() -> None:
    agg = ResultAggregator()
    plan = _plan(AgentName.FINN, AgentName.ATLAS)
    req_id = uuid4()

    r_finn = AgentResponseEnvelope(
        request_id=req_id,
        task_id=plan.task_id,
        correlation_id="c1",
        agent_name=AgentName.FINN,
        execution_status="success",
        findings=["Duplicate finding", "FINN revenue summary"],
        metrics={"total_revenue": "1000.00"},
        evidence_references=["finn://tx/1"],
        data_source="synthetic_fixture",
        is_mock=True,
        period_label="last_30_days",
        currency="USD",
        confidence=0.8,
    )
    r_atlas = AgentResponseEnvelope(
        request_id=req_id,
        task_id=plan.task_id,
        correlation_id="c1",
        agent_name=AgentName.ATLAS,
        execution_status="success",
        findings=["Duplicate finding", "ATLAS revenue summary"],
        metrics={"total_revenue": "1250.00"},
        evidence_references=["atlas://merchants/1"],
        data_source="supabase_rls",
        is_mock=False,
        period_label="last_90_days",
        currency="EUR",
        confidence=0.85,
    )

    result = agg.aggregate(plan=plan, responses=[r_finn, r_atlas], correlation_id="c1")
    assert set(result.successful_agents) == {AgentName.FINN, AgentName.ATLAS}
    assert result.failed_agents == []
    assert result.partial_success is False
    # Duplicate finding deduplicated (3 unique findings instead of 4)
    assert len(result.findings) == 3
    # Period, currency, and mixed mock/live conflicts detected
    conflict_descs = " ".join(c.description for c in result.conflicts)
    assert "different periods" in conflict_descs
    assert "Incompatible currencies" in conflict_descs
    assert "Mixed synthetic" in conflict_descs


def test_aggregator_all_agents_fail_and_partial_success() -> None:
    agg = ResultAggregator()
    plan = _plan(AgentName.FINN, AgentName.SHERLOCK, AgentName.ATLAS)

    # All fail
    res_all_fail = agg.aggregate(
        plan=plan,
        responses=[
            SubAgentResponse(
                agent_name=AgentName.FINN, execution_status="failed", limitations=["f1"]
            ),
            SubAgentResponse(
                agent_name=AgentName.SHERLOCK, execution_status="timeout", limitations=["s1"]
            ),
            SubAgentResponse(
                agent_name=AgentName.ATLAS, execution_status="cancelled", limitations=["a1"]
            ),
        ],
    )
    assert res_all_fail.successful_agents == []
    assert set(res_all_fail.failed_agents) == {AgentName.FINN, AgentName.SHERLOCK, AgentName.ATLAS}
    assert res_all_fail.partial_success is False
    assert res_all_fail.overall_confidence == 0.0

    # Partial success: 2 succeed, 1 fails
    res_partial = agg.aggregate(
        plan=plan,
        responses=[
            SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="success",
                findings=["FINN ok"],
                evidence_references=["mock://finn/1"],
                confidence=0.8,
            ),
            SubAgentResponse(
                agent_name=AgentName.SHERLOCK,
                execution_status="success",
                findings=["SHERLOCK ok"],
                evidence_references=["mock://sherlock/1"],
                confidence=0.75,
            ),
            SubAgentResponse(
                agent_name=AgentName.ATLAS,
                execution_status="timeout",
                limitations=["ATLAS timed out"],
            ),
        ],
    )
    assert res_partial.partial_success is True
    assert set(res_partial.successful_agents) == {AgentName.FINN, AgentName.SHERLOCK}
    assert res_partial.failed_agents == [AgentName.ATLAS]


async def test_execution_manager_dispatch_envelope_roundtrip() -> None:
    from src.agents.atlas.agent import AtlasAgent

    engine = PermissionEngine(audit_service=AuditService())
    atlas = AtlasAgent(permission_engine=engine)
    mgr = ExecutionManager(adapters={AgentName.ATLAS: atlas})

    ident = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.BUSINESS_ANALYST,
        account_status="active",
        request_id="corr-env-1",
        authorized_scope=DataScope.BUSINESS_SCOPE,
    )
    ctx = await engine.authorize_agent(identity=ident, agent=AgentName.ATLAS)
    env = AgentRequestEnvelope(
        request_id=uuid4(),
        task_id=uuid4(),
        correlation_id="corr-env-1",
        target_agent=AgentName.ATLAS,
        identity=ident,
        execution_context=ctx,
        intent="Analyze merchant performance",
        permitted_scope=DataScope.BUSINESS_SCOPE,
        approved_context_refs={"note": "safe", "jwt": "must-be-stripped"},
    )
    resp_env = await mgr.dispatch_envelope(
        envelope=env,
        authorized_contexts={AgentName.ATLAS: ctx},
    )
    assert resp_env.correlation_id == "corr-env-1"
    assert resp_env.execution_status == "success"
    assert resp_env.is_mock is True
