"""Security, permission, and NEXUS integration tests for Phase 4 FINN."""

from uuid import uuid4

import pytest
from src.agents.finn.agent import FinnAgent
from src.agents.finn.data_provider import GatewayFinancialDataProvider
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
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
        request_id="req-finn-sec",
        authorized_scope=scope,
    )


async def test_finn_enforces_cross_customer_and_role_isolation() -> None:
    audit = AuditService()
    engine = PermissionEngine(audit_service=audit)
    finn = FinnAgent(permission_engine=engine)

    allowed_cust = uuid4()
    other_cust = uuid4()
    risk_id = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
    with pytest.raises(AuthorizationError):
        await engine.authorize_agent(identity=risk_id, agent=AgentName.FINN)

    admin_id = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    agent_ctx = await engine.authorize_agent(identity=admin_id, agent=AgentName.FINN)

    # Cross-customer access denied
    with pytest.raises(AuthorizationError) as exc_info:
        await finn.analyze(
            identity=admin_id,
            agent_ctx=agent_ctx,
            query="Analyze account balances",
            customer_id=other_cust,
            scoped_customer_ids=(allowed_cust,),
        )
    assert exc_info.value.error_code == "cross_customer_access_denied"

    # Invalid agent_ctx (SHERLOCK trying to invoke FINN directly) rejected
    bad_ctx = AgentExecutionContext(
        agent=AgentName.SHERLOCK,
        effective_scope=DataScope.ADMIN_SCOPE,
        issued_by="nexus_orchestrator",
    )
    with pytest.raises(AuthorizationError):
        await finn.analyze(
            identity=admin_id,
            agent_ctx=bad_ctx,
            query="Analyze account balances",
            customer_id=allowed_cust,
        )


async def test_finn_business_scope_cannot_fetch_individual_financial_records() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    provider = GatewayFinancialDataProvider(permission_engine=engine)
    biz_id = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
    with pytest.raises(AuthorizationError):
        await engine.authorize_agent(identity=biz_id, agent=AgentName.FINN)

    # Even with an internal FINN context, BUSINESS_SCOPE cannot fetch individual account balances
    agent_ctx = AgentExecutionContext(
        agent=AgentName.FINN,
        effective_scope=DataScope.BUSINESS_SCOPE,
        issued_by="nexus_orchestrator",
    )
    cust_id = uuid4()
    with pytest.raises(AuthorizationError) as exc_info:
        await provider.fetch_accounts(
            identity=biz_id,
            agent_ctx=agent_ctx,
            customer_ids=(cust_id,),
            scoped_customer_ids=(cust_id,),
        )
    assert exc_info.value.error_code in {
        "agent_context_mismatch",
        "agent_not_permitted",
        "agent_not_permitted_for_role",
        "scope_not_permitted_for_tool",
    }


async def test_nexus_executes_default_synthetic_finn_with_customer_id() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    cust_id = uuid4()
    admin_id = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)

    status, plan, result, error = await orch.run_task(
        task_id=uuid4(),
        identity=admin_id,
        query="Analyze account balances, spending trends, and fraud alerts",
        customer_id=cust_id,
    )
    assert error is None
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert set(plan.selected_agents) == {AgentName.FINN, AgentName.SHERLOCK}
    assert result is not None
    assert result.contains_mock_data is True
    assert "finn" in result.metrics
    # Independently verified synthetic fixture totals:
    # credits=3200.00, debits=365.40 (245.40 + 120.00 in last 30d), net=2834.60
    assert result.metrics["finn"]["total_credits"] == "3200.00"
    assert result.metrics["finn"]["total_debits"] == "365.40"
    assert result.metrics["finn"]["net_cash_flow"] == "2834.60"


async def test_nexus_handles_finn_failure_with_safe_partial_result() -> None:
    class _BrokenProvider:
        data_source = "broken"
        is_mock = True

        async def fetch_accounts(self, **kwargs: object) -> list[dict[str, object]]:
            _ = kwargs
            raise AuthorizationError("Simulated scope denial", error_code="scope_denied")

        async def fetch_transactions(self, **kwargs: object) -> list[dict[str, object]]:
            _ = kwargs
            return []

    class _OkAtlas:
        @property
        def agent_name(self) -> str:
            return AgentName.ATLAS.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            _ = (task, agent_ctx)
            return SubAgentResponse(
                agent_name=AgentName.ATLAS,
                execution_status="success",
                findings=["[MOCK] Merchant volume ok"],
                evidence_references=["mock://atlas/1"],
                confidence=0.85,
                is_mock=True,
            )

    engine = PermissionEngine(audit_service=AuditService())
    finn = FinnAgent(permission_engine=engine, data_provider=_BrokenProvider())  # type: ignore[arg-type]
    orch = NexusOrchestrator(
        permission_engine=engine,
        adapters={AgentName.FINN: finn, AgentName.ATLAS: _OkAtlas()},
    )
    admin_id = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    status, _, result, _ = await orch.run_task(
        task_id=uuid4(),
        identity=admin_id,
        query="Analyze spending and merchant performance",
        customer_id=uuid4(),
    )
    assert status == TaskStatus.COMPLETED
    assert result is not None
    assert result.partial_success is True
    assert any("Simulated scope denial" in lim for lim in result.limitations)


async def test_finn_without_identity_fails_closed() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    finn = FinnAgent(permission_engine=engine)
    ctx = AgentExecutionContext(
        agent=AgentName.FINN,
        effective_scope=DataScope.ADMIN_SCOPE,
        issued_by="nexus_orchestrator",
    )
    resp = await finn.execute(
        SubAgentTaskInput(task_id=uuid4(), target_agent=AgentName.FINN, objective="Balance"),
        ctx,
    )
    assert resp.execution_status == "failed"
    assert "Missing trusted IdentityContext" in resp.limitations[0]
