"""Phase 9 Step 3: Multi-Agent Reliability Tests (NEXUS, FINN, SHERLOCK, ATLAS)."""

import asyncio
from uuid import uuid4

import pytest
from src.agents.atlas.agent import AtlasAgent
from src.agents.finn.agent import FinnAgent
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import (
    ExecutionPlan,
    ExecutionStrategy,
    IntentCategory,
    SubAgentResponse,
    SubAgentTaskInput,
)
from src.agents.sherlock.agent import SherlockAgent
from src.audit.service import AuditService, InMemoryAuditRepository
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.orchestration.protocol import (
    AgentRequestEnvelope,
    AgentResponseEnvelope,
    sanitize_shared_context,
)
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName, TaskStatus
from src.validation.aggregator import ResultAggregator
from src.validation.normalizer import NormalizedAgentOutput
from src.validation.validator import OutputValidator


def _identity(
    role: DashboardRole = DashboardRole.ADMIN,
    scope: DataScope = DataScope.ADMIN_SCOPE,
    request_id: str = "req-p9-rel-001",
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id=request_id,
        authorized_scope=scope,
    )


class _FailingAdapter:
    def __init__(self, name: str, exc: Exception | None = None) -> None:
        self._name = name
        self._exc = exc
        self.calls = 0

    @property
    def agent_name(self) -> str:
        return self._name

    async def execute(
        self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
    ) -> SubAgentResponse:
        _ = (task, agent_ctx)
        self.calls += 1
        if self._exc is not None:
            raise self._exc
        return SubAgentResponse(
            agent_name=AgentName(self._name),
            execution_status="failed",
            limitations=["Simulated sub-agent failure."],
            is_mock=True,
        )


class _SlowAdapter:
    def __init__(
        self, name: str, delay_s: float, started_event: asyncio.Event | None = None
    ) -> None:
        self._name = name
        self._delay_s = delay_s
        self._started_event = started_event
        self.calls = 0

    @property
    def agent_name(self) -> str:
        return self._name

    async def execute(
        self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
    ) -> SubAgentResponse:
        _ = (task, agent_ctx)
        self.calls += 1
        if self._started_event is not None:
            self._started_event.set()
        await asyncio.sleep(self._delay_s)
        return SubAgentResponse(
            agent_name=AgentName(self._name),
            execution_status="success",
            findings=["Late finding"],
            evidence_references=["synthetic://late/1"],
            confidence=0.8,
            is_mock=True,
        )


class TestNexusMultiAgentReliability:
    @pytest.mark.asyncio
    async def test_parallel_and_sequential_multi_agent_execution(self) -> None:
        audit_svc = AuditService(repository=InMemoryAuditRepository())
        perm = PermissionEngine(audit_service=audit_svc)
        orch = NexusOrchestrator(permission_engine=perm)
        admin = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)

        # Multi-domain parallel/sequential query invoking FINN + SHERLOCK + ATLAS
        status, plan, result, error = await orch.run_task(
            task_id=uuid4(),
            identity=admin,
            query=(
                "Analyze customer spending summary, investigate fraud velocity anomalies, "
                "and evaluate merchant revenue KPIs"
            ),
            customer_id=uuid4(),
        )
        assert error is None
        assert status == TaskStatus.COMPLETED
        assert plan is not None
        assert result is not None
        assert len(result.successful_agents) >= 2
        assert result.contains_mock_data is True

    @pytest.mark.asyncio
    async def test_partial_agent_failure_preserves_attribution_without_fabricating_success(
        self,
    ) -> None:
        audit_svc = AuditService(repository=InMemoryAuditRepository())
        perm = PermissionEngine(audit_service=audit_svc)
        failing_sherlock = _FailingAdapter(
            "sherlock", exc=RuntimeError("simulated sherlock failure")
        )
        orch = NexusOrchestrator(
            permission_engine=perm,
            adapters={
                AgentName.FINN: FinnAgent(permission_engine=perm),
                AgentName.SHERLOCK: failing_sherlock,
                AgentName.ATLAS: AtlasAgent(permission_engine=perm),
            },
            max_retries=1,
        )
        admin = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        status, _, result, _ = await orch.run_task(
            task_id=uuid4(),
            identity=admin,
            query="Summarize spending and investigate fraud anomalies",
            customer_id=uuid4(),
        )
        assert result is not None
        assert AgentName.SHERLOCK in result.failed_agents
        assert AgentName.SHERLOCK not in result.successful_agents
        assert AgentName.FINN in result.successful_agents
        assert result.partial_success is True
        assert status == TaskStatus.PARTIAL
        # Non-timeout exception fails fast on first attempt (no retry amplification)
        assert failing_sherlock.calls == 1

    @pytest.mark.asyncio
    async def test_agent_timeout_bounded_retries_and_cancellation(self) -> None:
        audit_svc = AuditService(repository=InMemoryAuditRepository())
        perm = PermissionEngine(audit_service=audit_svc)
        slow_finn = _SlowAdapter("finn", delay_s=0.5)
        orch = NexusOrchestrator(
            permission_engine=perm,
            adapters={
                AgentName.FINN: slow_finn,
                AgentName.SHERLOCK: SherlockAgent(permission_engine=perm),
                AgentName.ATLAS: AtlasAgent(permission_engine=perm),
            },
            timeout_seconds=0.05,
            max_retries=1,
        )
        admin = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        status, _, result, _ = await orch.run_task(
            task_id=uuid4(),
            identity=admin,
            query="Summarize customer spending",
        )
        assert slow_finn.calls <= 2
        assert status in {TaskStatus.FAILED, TaskStatus.COMPLETED}
        if result is not None:
            assert AgentName.FINN not in result.successful_agents

        # Cancellation propagation (deterministic event-based sync)
        started = asyncio.Event()
        cancel_orch = NexusOrchestrator(
            permission_engine=perm,
            adapters={
                AgentName.FINN: _SlowAdapter("finn", delay_s=2.0, started_event=started),
                AgentName.SHERLOCK: SherlockAgent(permission_engine=perm),
                AgentName.ATLAS: AtlasAgent(permission_engine=perm),
            },
            timeout_seconds=2.0,
            max_retries=0,
        )
        slow_task = asyncio.create_task(
            cancel_orch.run_task(
                task_id=uuid4(),
                identity=admin,
                query="Summarize customer spending",
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        slow_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await slow_task

    @pytest.mark.asyncio
    async def test_sub_agents_cannot_invoke_each_other_or_bypass_nexus(self) -> None:
        audit_svc = AuditService(repository=InMemoryAuditRepository())
        perm = PermissionEngine(audit_service=audit_svc)
        for agent in (
            FinnAgent(permission_engine=perm),
            SherlockAgent(permission_engine=perm),
            AtlasAgent(permission_engine=perm),
        ):
            assert not hasattr(agent, "orchestrator")
            assert not hasattr(agent, "_execution_manager")

        # Business analyst cannot route to SHERLOCK
        biz = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
        orch = NexusOrchestrator(permission_engine=perm)
        _, plan, result, _ = await orch.run_task(
            task_id=uuid4(),
            identity=biz,
            query="Investigate fraud alerts and suspicious transactions",
        )
        if plan is not None:
            assert AgentName.SHERLOCK not in plan.selected_agents
        if result is not None:
            assert AgentName.SHERLOCK not in result.successful_agents


class TestValidationAggregationAndEnvelopeReliability:
    def test_duplicate_findings_conflicting_metrics_and_currency_conflicts(self) -> None:
        task_id = uuid4()
        plan = ExecutionPlan(
            task_id=task_id,
            user_id=uuid4(),
            dashboard_role=DashboardRole.ADMIN,
            intent=IntentCategory.MULTI_DOMAIN,
            candidate_agents=[AgentName.FINN, AgentName.ATLAS],
            selected_agents=[AgentName.FINN, AgentName.ATLAS],
            execution_strategy=ExecutionStrategy.PARALLEL,
        )
        env_finn = AgentResponseEnvelope(
            request_id=uuid4(),
            task_id=task_id,
            correlation_id="corr-p9-agg",
            agent_name=AgentName.FINN,
            execution_status="success",
            findings=["High spend observed", "High spend observed"],
            evidence_references=["synthetic://txn/1"],
            metrics={"total_spend": "100.00"},
            currency="USD",
            period_label="2026-11",
            confidence=0.85,
            is_mock=True,
        )
        env_atlas = AgentResponseEnvelope(
            request_id=uuid4(),
            task_id=task_id,
            correlation_id="corr-p9-agg",
            agent_name=AgentName.ATLAS,
            execution_status="success",
            findings=["High spend observed"],
            evidence_references=["synthetic://merchant/1"],
            metrics={"total_spend": "250.00"},
            currency="EUR",
            period_label="2026-10",
            confidence=0.80,
            is_mock=True,
        )
        aggregator = ResultAggregator()
        agg = aggregator.aggregate(
            plan=plan,
            responses=[env_finn, env_atlas],
            correlation_id="corr-p9-agg",
        )
        # Conflicts (currency/metric/period) are surfaced, never silently merged
        assert len(agg.conflicts) >= 1 or any("currency" in lim.lower() for lim in agg.limitations)

    def test_correlation_mismatch_invalid_agent_and_context_sanitization(self) -> None:
        task_id = uuid4()
        out = NormalizedAgentOutput(
            request_id=uuid4(),
            task_id=task_id,
            correlation_id="corr-wrong",
            agent_name=AgentName.SHERLOCK,
            execution_status="success",
            findings=["Finding"],
            evidence_references=["synthetic://txn/1"],
            confidence=0.9,
            is_mock=True,
        )
        res = OutputValidator().validate(
            out,
            expected_agents={AgentName.FINN},
            expected_task_id=task_id,
            expected_correlation_id="corr-expected",
        )
        assert res.valid is False
        codes = {issue.code for issue in res.issues}
        assert "unexpected_agent_attribution" in codes
        assert "correlation_id_mismatch" in codes

        # Untrusted shared context sanitization strips PII/unauthorized fields
        sanitized = sanitize_shared_context(
            {
                "summary": "Safe analytical summary",
                "ssn": "999-99-9999",
                "raw_records": [{"amount": 100}],
                "role_override": "admin",
                "jwt": "eyJ.secret.sig",
            }
        )
        assert "ssn" not in sanitized
        assert "raw_records" not in sanitized
        assert "role_override" not in sanitized
        assert "jwt" not in sanitized
        assert "summary" in sanitized
        assert AgentRequestEnvelope.__name__ == "AgentRequestEnvelope"
        assert AgentResponseEnvelope.__name__ == "AgentResponseEnvelope"
