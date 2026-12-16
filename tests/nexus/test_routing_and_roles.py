"""Tests for NEXUS intent classification, planning, and role-based routing."""

from uuid import uuid4

import pytest
from src.agents.nexus.classifier import IntentClassifier
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import ExecutionStrategy, IntentCategory
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName, TaskStatus


def _identity(role: DashboardRole, scope: DataScope) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id="req-nexus-routing",
        authorized_scope=scope,
    )


def test_intent_classifier_routes_selectively() -> None:
    classifier = IntentClassifier()
    intent_fin, agents_fin = classifier.classify(
        "Analyze customer account balances and spending trends"
    )
    assert intent_fin == IntentCategory.FINANCIAL_INTELLIGENCE
    assert agents_fin == [AgentName.FINN]

    intent_fraud, agents_fraud = classifier.classify("Investigate suspicious fraud velocity alerts")
    assert intent_fraud == IntentCategory.FRAUD_INVESTIGATION
    assert agents_fraud == [AgentName.SHERLOCK]

    intent_biz, agents_biz = classifier.classify(
        "Compare merchant revenue and customer segmentation"
    )
    assert intent_biz == IntentCategory.BUSINESS_INTELLIGENCE
    assert agents_biz == [AgentName.ATLAS]

    intent_multi, agents_multi = classifier.classify(
        "Check spending trends, suspicious anomalies, and merchant revenue"
    )
    assert intent_multi == IntentCategory.MULTI_DOMAIN
    assert set(agents_multi) == {AgentName.FINN, AgentName.SHERLOCK, AgentName.ATLAS}

    intent_none, agents_none = classifier.classify("Hello there, what time is it?")
    assert intent_none == IntentCategory.UNRELATED
    assert agents_none == []


async def test_admin_can_invoke_all_three_sub_agents() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    status, plan, result, error = await orch.run_task(
        task_id=uuid4(),
        identity=_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE),
        query="Analyze spending trends, fraud alerts, and merchant performance",
    )
    assert error is None
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert set(plan.selected_agents) == {AgentName.FINN, AgentName.SHERLOCK, AgentName.ATLAS}
    assert result is not None
    assert result.contains_mock_data is True


async def test_risk_analyst_cannot_invoke_atlas() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    status, plan, result, _ = await orch.run_task(
        task_id=uuid4(),
        identity=_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
        query="Analyze spending patterns, fraud alerts, and merchant revenue",
    )
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert AgentName.ATLAS in plan.denied_agents
    assert AgentName.ATLAS not in plan.selected_agents
    assert set(plan.selected_agents) == {AgentName.FINN, AgentName.SHERLOCK}
    assert result is not None
    assert any("not authorized to invoke: atlas" in lim for lim in result.limitations)


async def test_risk_analyst_atlas_only_request_is_rejected() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    status, plan, result, _ = await orch.run_task(
        task_id=uuid4(),
        identity=_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
        query="Compare merchant revenue",
    )

    assert status == TaskStatus.REJECTED
    assert plan is not None
    assert plan.denied_agents == [AgentName.ATLAS]
    assert plan.selected_agents == []
    assert result is not None
    assert result.successful_agents == []
    assert result.findings == []
    assert any("not authorized to invoke: atlas" in lim for lim in result.limitations)


async def test_business_analyst_cannot_invoke_sherlock() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    status, plan, result, _ = await orch.run_task(
        task_id=uuid4(),
        identity=_identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE),
        query="Analyze spending patterns, fraud alerts, and merchant revenue",
    )
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert AgentName.SHERLOCK in plan.denied_agents
    assert AgentName.SHERLOCK not in plan.selected_agents
    assert set(plan.selected_agents) == {AgentName.FINN, AgentName.ATLAS}
    assert result is not None
    assert any("not authorized to invoke: sherlock" in lim for lim in result.limitations)


async def test_customer_is_rejected_by_nexus() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    with pytest.raises(AuthorizationError):
        await orch.run_task(
            task_id=uuid4(),
            identity=_identity(DashboardRole.CUSTOMER, DataScope.NONE),
            query="Analyze my account balances",
        )


async def test_unrelated_query_invokes_zero_sub_agents() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    status, plan, result, _ = await orch.run_task(
        task_id=uuid4(),
        identity=_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE),
        query="Good morning",
    )
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert plan.execution_strategy == ExecutionStrategy.NONE
    assert plan.selected_agents == []
    assert result is not None
    assert result.findings == []


_ROUTING_SCENARIOS: list[tuple[str, IntentCategory, frozenset[AgentName]]] = [
    (
        "Analyze monthly spending and personal cash flow",
        IntentCategory.FINANCIAL_INTELLIGENCE,
        frozenset({AgentName.FINN}),
    ),
    (
        "Analyze business revenue, merchant performance and customer growth",
        IntentCategory.BUSINESS_INTELLIGENCE,
        frozenset({AgentName.ATLAS}),
    ),
    (
        "Investigate suspicious transactions and fraud indicators",
        IntentCategory.FRAUD_INVESTIGATION,
        frozenset({AgentName.SHERLOCK}),
    ),
    (
        "Analyze spending trends and investigate suspicious transactions",
        IntentCategory.MULTI_DOMAIN,
        frozenset({AgentName.FINN, AgentName.SHERLOCK}),
    ),
    (
        "Analyze business revenue and investigate suspicious transactions",
        IntentCategory.MULTI_DOMAIN,
        frozenset({AgentName.ATLAS, AgentName.SHERLOCK}),
    ),
    (
        "Analyze customer spending and business merchant performance",
        IntentCategory.MULTI_DOMAIN,
        frozenset({AgentName.FINN, AgentName.ATLAS}),
    ),
    (
        "Analyze business revenue, spending patterns and fraud indicators",
        IntentCategory.MULTI_DOMAIN,
        frozenset({AgentName.FINN, AgentName.ATLAS, AgentName.SHERLOCK}),
    ),
    ("Explain how an AI transformer works", IntentCategory.UNRELATED, frozenset()),
]


@pytest.mark.parametrize("query,expected_intent,expected_agents", _ROUTING_SCENARIOS)
def test_intent_classifier_routes_required_scenarios(
    query: str, expected_intent: IntentCategory, expected_agents: frozenset[AgentName]
) -> None:
    classifier = IntentClassifier()
    intent, agents = classifier.classify(query)
    assert intent == expected_intent
    assert set(agents) == set(expected_agents)


def test_exact_failing_sherlock_query_routes_only_to_sherlock() -> None:
    query = (
        "Investigate suspicious transaction patterns in my authorized financial data. "
        "Identify unusual transactions, explain the anomalies, and provide evidence-based "
        "risk findings. Do not classify an anomaly as confirmed fraud without sufficient "
        "evidence."
    )
    intent, agents = IntentClassifier().classify(query)
    assert intent == IntentCategory.FRAUD_INVESTIGATION
    assert agents == [AgentName.SHERLOCK]


def test_exact_business_analytics_query_routes_only_to_atlas() -> None:
    query = (
        "Analyze business revenue trends, customer growth, merchant performance, "
        "and transaction volume across the available authorized business data. "
        "Identify important business patterns and provide evidence-based recommendations."
    )
    intent, agents = IntentClassifier().classify(query)
    assert intent == IntentCategory.BUSINESS_INTELLIGENCE
    assert agents == [AgentName.ATLAS]


async def test_exact_business_query_plan_and_result_remain_consistent() -> None:
    query = (
        "Analyze business revenue trends, customer growth, merchant performance, "
        "and transaction volume across the available authorized business data. "
        "Identify important business patterns and provide evidence-based recommendations."
    )
    status, plan, result, error = await _run(
        role=DashboardRole.ADMIN,
        scope=DataScope.ADMIN_SCOPE,
        query=query,
    )
    assert error is None
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert plan.intent == IntentCategory.BUSINESS_INTELLIGENCE
    assert plan.candidate_agents == [AgentName.ATLAS]
    assert plan.selected_agents == [AgentName.ATLAS]
    assert plan.execution_strategy == ExecutionStrategy.SINGLE
    assert result is not None
    assert result.intent == IntentCategory.BUSINESS_INTELLIGENCE
    assert result.selected_agents == [AgentName.ATLAS]
    assert result.successful_agents == [AgentName.ATLAS]
    assert AgentName.FINN not in result.successful_agents


async def test_exact_failing_query_plan_and_result_remain_consistent() -> None:
    query = (
        "Investigate suspicious transaction patterns in my authorized financial data. "
        "Identify unusual transactions, explain the anomalies, and provide evidence-based "
        "risk findings. Do not classify an anomaly as confirmed fraud without sufficient "
        "evidence."
    )
    status, plan, result, error = await _run(
        role=DashboardRole.ADMIN,
        scope=DataScope.ADMIN_SCOPE,
        query=query,
    )
    assert error is None
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert plan.intent == IntentCategory.FRAUD_INVESTIGATION
    assert plan.candidate_agents == [AgentName.SHERLOCK]
    assert plan.selected_agents == [AgentName.SHERLOCK]
    assert plan.execution_strategy == ExecutionStrategy.SINGLE
    assert result is not None
    assert result.intent == IntentCategory.FRAUD_INVESTIGATION
    assert result.selected_agents == [AgentName.SHERLOCK]
    assert result.successful_agents == [AgentName.SHERLOCK]
    assert AgentName.FINN not in result.successful_agents

async def _run(
    *,
    role: DashboardRole,
    scope: DataScope,
    query: str,
) -> tuple[TaskStatus, object, object, str | None]:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    return await orch.run_task(
        task_id=uuid4(),
        identity=_identity(role, scope),
        query=query,
    )


# --- Admin: every permitted agent executes; unrelated query selects none. ---

@pytest.mark.parametrize("query,expected_intent,expected_agents", _ROUTING_SCENARIOS)
async def test_admin_routes_required_scenarios(
    query: str, expected_intent: IntentCategory, expected_agents: frozenset[AgentName]
) -> None:
    status, plan, result, error = await _run(
        role=DashboardRole.ADMIN, scope=DataScope.ADMIN_SCOPE, query=query
    )
    assert error is None, f"unexpected error: {error}"
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert plan.intent == expected_intent
    assert set(plan.selected_agents) == set(expected_agents)
    assert result is not None


# --- Risk Analyst: FINN + SHERLOCK permitted; ATLAS denied by default. ---

@pytest.mark.parametrize("query,expected_intent,expected_agents", _ROUTING_SCENARIOS)
async def test_risk_analyst_executes_only_permitted_agents(
    query: str, expected_intent: IntentCategory, expected_agents: frozenset[AgentName]
) -> None:
    status, plan, result, _ = await _run(
        role=DashboardRole.RISK_ANALYST, scope=DataScope.RISK_SCOPE, query=query
    )
    assert plan is not None
    assert plan.intent == expected_intent
    selected = set(plan.selected_agents)
    # Only agents permitted for the role may be selected.
    assert selected <= {AgentName.FINN, AgentName.SHERLOCK}
    assert AgentName.ATLAS not in selected
    # ATLAS-only requests from a risk analyst are rejected, never executed.
    if expected_agents == frozenset({AgentName.ATLAS}):
        assert status == TaskStatus.REJECTED
        assert plan.selected_agents == []
        assert AgentName.ATLAS in plan.denied_agents
        assert result is not None
        assert result.successful_agents == []
    else:
        assert status == TaskStatus.COMPLETED
        assert result is not None
        assert set(result.successful_agents) <= selected


# --- Business Analyst: FINN + ATLAS permitted; SHERLOCK denied by default. ---

@pytest.mark.parametrize("query,expected_intent,expected_agents", _ROUTING_SCENARIOS)
async def test_business_analyst_executes_only_permitted_agents(
    query: str, expected_intent: IntentCategory, expected_agents: frozenset[AgentName]
) -> None:
    status, plan, result, _ = await _run(
        role=DashboardRole.BUSINESS_ANALYST, scope=DataScope.BUSINESS_SCOPE, query=query
    )
    assert plan is not None
    assert plan.intent == expected_intent
    selected = set(plan.selected_agents)
    # Only agents permitted for the role may be selected.
    assert selected <= {AgentName.FINN, AgentName.ATLAS}
    assert AgentName.SHERLOCK not in selected
    # SHERLOCK-only requests from a business analyst are rejected, never executed.
    if expected_agents == frozenset({AgentName.SHERLOCK}):
        assert status == TaskStatus.REJECTED
        assert plan.selected_agents == []
        assert AgentName.SHERLOCK in plan.denied_agents
        assert result is not None
        assert result.successful_agents == []
    else:
        assert status == TaskStatus.COMPLETED
        assert result is not None
        assert set(result.successful_agents) <= selected


# --- Customer: no agent access; NEXUS gate rejects outright. ---

@pytest.mark.parametrize("query,expected_intent,expected_agents", _ROUTING_SCENARIOS)
async def test_customer_rejected_for_all_scenarios(
    query: str, expected_intent: IntentCategory, expected_agents: frozenset[AgentName]
) -> None:
    from src.api.exceptions import AuthorizationError

    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    with pytest.raises(AuthorizationError):
        await orch.run_task(
            task_id=uuid4(),
            identity=_identity(DashboardRole.CUSTOMER, DataScope.NONE),
            query=query,
        )
