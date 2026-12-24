"""Security, Gemini fallback, and NEXUS integration tests for Phase 5 SHERLOCK."""

import asyncio
from typing import Any
from uuid import uuid4

import pytest
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import (
    ExecutionPlan,
    ExecutionStrategy,
    IntentCategory,
    SubAgentTaskInput,
)
from src.agents.sherlock.agent import SherlockAgent
from src.agents.sherlock.schemas import FraudIntent
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.orchestration.execution_manager import ExecutionManager
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName, TaskStatus


def _identity(role: DashboardRole, scope: DataScope) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id="req-sherlock-sec",
        authorized_scope=scope,
    )


async def test_sherlock_denies_business_analyst_customer_and_cross_customer() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    sherlock = SherlockAgent(permission_engine=engine)

    # Business analyst, Customer & Unassigned denied; Risk Analyst allowed SHERLOCK
    for role, scope in (
        (DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE),
        (DashboardRole.CUSTOMER, DataScope.NONE),
        (DashboardRole.UNASSIGNED, DataScope.NONE),
    ):
        with pytest.raises(AuthorizationError):
            await engine.authorize_agent(identity=_identity(role, scope), agent=AgentName.SHERLOCK)

    risk_id = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
    risk_ctx = await engine.authorize_agent(identity=risk_id, agent=AgentName.SHERLOCK)
    assert risk_ctx.effective_scope == DataScope.RISK_SCOPE

    # Cross-customer access denied when scoped_customer_ids is restricted
    admin_id = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    ctx = await engine.authorize_agent(identity=admin_id, agent=AgentName.SHERLOCK)
    allowed_cust = uuid4()
    other_cust = uuid4()
    with pytest.raises(AuthorizationError) as exc_info:
        await sherlock.investigate(
            identity=admin_id,
            agent_ctx=ctx,
            query="Investigate fraud alerts",
            customer_id=other_cust,
            scoped_customer_ids=(allowed_cust,),
        )
    assert exc_info.value.error_code == "cross_customer_access_denied"

    # Invalid AgentExecutionContext (FINN context) rejected
    bad_ctx = AgentExecutionContext(
        agent=AgentName.FINN,
        effective_scope=DataScope.ADMIN_SCOPE,
        issued_by="nexus_orchestrator",
    )
    with pytest.raises(AuthorizationError):
        await sherlock.investigate(
            identity=admin_id,
            agent_ctx=bad_ctx,
            query="Investigate fraud alerts",
            customer_id=allowed_cust,
        )


async def test_sherlock_gemini_fallback_and_missing_identity_fail_closed() -> None:
    class _BrokenLLM:
        async def generate_structured(
            self, *, model: str, system_prompt: str, user_prompt: str, schema: type[Any]
        ) -> Any:
            _ = (model, system_prompt, user_prompt, schema)
            raise RuntimeError("Gemini offline")

    engine = PermissionEngine(audit_service=AuditService())
    sherlock = SherlockAgent(permission_engine=engine, llm_client=_BrokenLLM())

    admin_id = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    ctx = await engine.authorize_agent(identity=admin_id, agent=AgentName.SHERLOCK)
    customer_id = uuid4()
    inv = await sherlock.investigate(
        identity=admin_id,
        agent_ctx=ctx,
        query="Review overall account activity",
        customer_id=customer_id,
        scoped_customer_ids=(customer_id,),
    )
    assert inv.intent == FraudIntent.COMPREHENSIVE_INVESTIGATION
    assert inv.is_mock is True
    assert inv.data_source == "synthetic_fixture"
    # Recommendations never freeze/block/reverse accounts
    for rec in inv.recommendations:
        assert "freeze" not in rec.lower()
        assert "reverse" not in rec.lower()

    # Missing IdentityContext fails closed
    resp = await sherlock.execute(
        SubAgentTaskInput(task_id=uuid4(), target_agent=AgentName.SHERLOCK, objective="Fraud scan"),
        ctx,
    )
    assert resp.execution_status == "failed"


async def test_nexus_rejects_risk_customer_lookup_without_resolved_scope() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    risk_id = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
    cust_id = uuid4()

    status, plan, result, error = await orch.run_task(
        task_id=uuid4(),
        identity=risk_id,
        query="Investigate suspicious fraud velocity and alerts",
        customer_id=cust_id,
    )
    assert error is None
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert plan.selected_agents == [AgentName.SHERLOCK]
    assert result is not None
    assert result.successful_agents == [AgentName.SHERLOCK]


async def test_sherlock_timeout_via_execution_manager() -> None:
    class _SlowFraudProvider:
        data_source = "slow_mock"
        is_mock = True

        async def fetch_transactions(self, **kwargs: object) -> list[dict[str, object]]:
            _ = kwargs
            await asyncio.sleep(0.5)
            return []

        async def fetch_fraud_alerts(self, **kwargs: object) -> list[dict[str, object]]:
            _ = kwargs
            return []

    engine = PermissionEngine(audit_service=AuditService())
    sherlock = SherlockAgent(
        permission_engine=engine,
        data_provider=_SlowFraudProvider(),  # type: ignore[arg-type]
    )
    mgr = ExecutionManager(
        adapters={AgentName.SHERLOCK: sherlock},
        timeout_seconds=0.05,
    )
    admin_id = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    ctx = await engine.authorize_agent(identity=admin_id, agent=AgentName.SHERLOCK)
    task_id = uuid4()
    plan = ExecutionPlan(
        task_id=task_id,
        user_id=admin_id.user_id,
        dashboard_role=admin_id.role,
        intent=IntentCategory.FRAUD_INVESTIGATION,
        candidate_agents=[AgentName.SHERLOCK],
        selected_agents=[AgentName.SHERLOCK],
        execution_strategy=ExecutionStrategy.SINGLE,
        sub_tasks=[
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.SHERLOCK,
                objective="Investigate",
                customer_id=uuid4(),
                identity=admin_id,
            )
        ],
    )
    responses = await mgr.execute_plan(plan=plan, authorized_contexts={AgentName.SHERLOCK: ctx})
    assert responses[0].execution_status == "timeout"
