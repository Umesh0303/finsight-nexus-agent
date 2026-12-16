"""Phase 9 Step 6: Deterministic In-Process Performance & Resource Benchmarks."""

import asyncio
import statistics
import time
import tracemalloc
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from src.agents.atlas.agent import AtlasAgent
from src.agents.finn.agent import FinnAgent
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import SubAgentTaskInput
from src.agents.sherlock.agent import SherlockAgent
from src.approvals.catalog import ActionType, ResourceType, RiskTier
from src.approvals.engine import HumanInTheLoopApprovalEngine
from src.approvals.repository import InMemoryApprovalRepository
from src.approvals.risk_policy_evaluator import DeterministicRiskPolicyEvaluator
from src.approvals.schemas import (
    ApprovalDecision,
    ApprovalStatus,
    compute_canonical_payload_hash,
)
from src.audit.service import AuditService, InMemoryAuditRepository
from src.config.settings import Settings
from src.execution.adapters import AllowlistedAdapterRegistry
from src.execution.engine import ControlledActionExecutionEngine
from src.execution.repository import InMemoryExecutionRepository
from src.execution.schemas import ActionProposal, ExecutionStatus
from src.execution.verifier import (
    DeterministicVerificationEngine,
    InMemoryVerificationRepository,
)
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName

_NOW = datetime(2026, 12, 13, 22, 0, 0, tzinfo=UTC)


def _percentile(values_ms: list[float], pct: float) -> float:
    ordered = sorted(values_ms)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def _identity(
    role: DashboardRole = DashboardRole.ADMIN,
    scope: DataScope = DataScope.ADMIN_SCOPE,
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id="req-p9-perf",
        authorized_scope=scope,
    )


def _proposal(identity: IdentityContext, idx: int) -> ActionProposal:
    params: dict[str, Any] = {
        "case_title": f"Perf case {idx}",
        "severity": "high",
        "suspect_transaction_ids": [f"txn-perf-{idx}"],
    }
    p_hash = compute_canonical_payload_hash(
        action_type=ActionType.CREATE_FRAUD_CASE,
        target_resource_type=ResourceType.FRAUD_CASE.value,
        target_resource_id=f"case-perf-{idx}",
        permitted_scope=identity.authorized_scope,
        payload=params,
    )
    return ActionProposal(
        action_id=uuid4(),
        task_id=uuid4(),
        source_agent=AgentName.SHERLOCK,
        action_type=ActionType.CREATE_FRAUD_CASE,
        risk_tier=RiskTier.TIER_2_SENSITIVE,
        target_resource_type=ResourceType.FRAUD_CASE,
        target_resource_id=f"case-perf-{idx}",
        proposed_parameters=params,
        description="Performance benchmark action.",
        expected_outcome="Mock case created.",
        potential_impact="Mock only.",
        business_justification="Performance benchmark.",
        supporting_evidence=[f"txn-perf-{idx}"],
        verification_criteria=["mock_case_created"],
        confidence_score=0.9,
        requires_human_approval=True,
        permitted_scope=identity.authorized_scope,
        requester_user_id=identity.user_id,
        requester_role=identity.role,
        idempotency_key=f"idem-perf-{idx}-{uuid4()}",
        payload_hash=p_hash,
        created_at=_NOW,
        expires_at=_NOW + timedelta(hours=12),
        correlation_id=f"corr-perf-{idx}",
        is_mock=True,
    )


class TestPerformanceBenchmarks:
    @pytest.mark.asyncio
    async def test_api_health_and_readiness_latency_and_throughput(self) -> None:
        app = create_app(
            settings=Settings(
                _env_file=None,
                environment="development",
                log_level="WARNING",
            )
        )
        latencies_ms: list[float] = []
        errors = 0
        total = 100

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            t_start = time.perf_counter()

            async def _hit(i: int) -> None:
                nonlocal errors
                path = "/api/v1/health" if i % 2 == 0 else "/api/v1/ready"
                t0 = time.perf_counter()
                resp = await client.get(path)
                latencies_ms.append((time.perf_counter() - t0) * 1000)
                if resp.status_code != 200:
                    errors += 1

            await asyncio.gather(*[_hit(i) for i in range(total)])
            elapsed_s = time.perf_counter() - t_start

        rps = round(total / elapsed_s, 2)
        p50 = _percentile(latencies_ms, 50)
        p95 = _percentile(latencies_ms, 95)
        p99 = _percentile(latencies_ms, 99)
        print(
            f"[PERF-API-HEALTH] n={total} rps={rps} p50={p50}ms p95={p95}ms "
            f"p99={p99}ms err={errors}"
        )
        assert errors == 0
        assert p95 < 500.0

    @pytest.mark.asyncio
    async def test_nexus_and_individual_agent_latency_and_event_loop_lag(self) -> None:
        audit_svc = AuditService(repository=InMemoryAuditRepository())
        perm = PermissionEngine(audit_service=audit_svc)
        orch = NexusOrchestrator(permission_engine=perm)
        admin = _identity()

        # Individual agents
        agent_latencies: dict[str, float] = {}
        for agent_enum, agent_impl in (
            (AgentName.FINN, FinnAgent(permission_engine=perm)),
            (AgentName.SHERLOCK, SherlockAgent(permission_engine=perm)),
            (AgentName.ATLAS, AtlasAgent(permission_engine=perm)),
        ):
            ctx = await perm.authorize_agent(
                identity=admin, agent=agent_enum, issued_by="nexus_orchestrator"
            )
            t0 = time.perf_counter()
            await agent_impl.execute(
                SubAgentTaskInput(
                    task_id=uuid4(),
                    target_agent=agent_enum,
                    objective="Synthetic benchmark analysis",
                    identity=admin,
                ),
                ctx,
            )
            agent_latencies[agent_enum.value] = round((time.perf_counter() - t0) * 1000, 3)

        # Parallel NEXUS multi-agent orchestration + event-loop lag check
        orch_latencies: list[float] = []
        loop_lags_ms: list[float] = []
        stop_probe = False

        async def _lag_probe() -> None:
            while not stop_probe:
                t_s = time.perf_counter()
                await asyncio.sleep(0.01)
                drift = max(0.0, (time.perf_counter() - t_s - 0.01) * 1000)
                loop_lags_ms.append(drift)

        probe_task = asyncio.create_task(_lag_probe())
        try:
            async def _run_one() -> None:
                t0 = time.perf_counter()
                await orch.run_task(
                    task_id=uuid4(),
                    identity=admin,
                    query="Summarize spending, investigate fraud, and analyze merchant revenue",
                )
                orch_latencies.append((time.perf_counter() - t0) * 1000)

            await asyncio.gather(*[_run_one() for _ in range(15)])
        finally:
            stop_probe = True
            await probe_task

        p50 = _percentile(orch_latencies, 50)
        p95 = _percentile(orch_latencies, 95)
        p99 = _percentile(orch_latencies, 99)
        max_lag = round(max(loop_lags_ms) if loop_lags_ms else 0.0, 3)
        print(
            f"[PERF-ORCH] agents_ms={agent_latencies} n=15 p50={p50}ms p95={p95}ms "
            f"p99={p99}ms max_loop_lag={max_lag}ms"
        )
        assert p95 < 1000.0

    @pytest.mark.asyncio
    async def test_approval_execution_throughput_lock_cleanup_and_tracemalloc(self) -> None:
        audit_svc = AuditService(repository=InMemoryAuditRepository())
        perm = PermissionEngine(audit_service=audit_svc)
        evaluator = DeterministicRiskPolicyEvaluator(permission_engine=perm)
        app_repo = InMemoryApprovalRepository()
        exec_repo = InMemoryExecutionRepository()
        verif_repo = InMemoryVerificationRepository()
        app_engine = HumanInTheLoopApprovalEngine(
            repository=app_repo, policy_evaluator=evaluator, audit_service=audit_svc
        )
        exec_engine = ControlledActionExecutionEngine(
            approval_repository=app_repo,
            execution_repository=exec_repo,
            adapter_registry=AllowlistedAdapterRegistry(),
            policy_evaluator=evaluator,
            permission_engine=perm,
            verifier=DeterministicVerificationEngine(
                repository=verif_repo, audit_service=audit_svc
            ),
            audit_service=audit_svc,
        )

        req = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        appr = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        cycles = 100
        latencies_ms: list[float] = []

        tracemalloc.start()
        snap_before = tracemalloc.take_snapshot()
        t_start = time.perf_counter()

        for idx in range(cycles):
            t0 = time.perf_counter()
            prop = _proposal(req, idx)
            await app_engine.create_approval_request(proposal=prop, identity=req, now=_NOW)
            await app_engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=appr.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=appr,
            )
            outcome = await exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=req,
                requester_identity=req,
                now=_NOW + timedelta(minutes=2),
            )
            assert outcome.status == ExecutionStatus.COMPLETED
            latencies_ms.append((time.perf_counter() - t0) * 1000)

        elapsed_s = time.perf_counter() - t_start
        snap_after = tracemalloc.take_snapshot()
        tracemalloc.stop()
        diff_kb = round(
            sum(s.size_diff for s in snap_after.compare_to(snap_before, "lineno")) / 1024.0, 2
        )

        ops_per_sec = round(cycles / elapsed_s, 2)
        p50 = _percentile(latencies_ms, 50)
        p95 = _percentile(latencies_ms, 95)
        p99 = _percentile(latencies_ms, 99)
        mean_ms = round(statistics.mean(latencies_ms), 3)
        print(
            f"[PERF-EXEC] cycles={cycles} ops_s={ops_per_sec} mean={mean_ms}ms "
            f"p50={p50}ms p95={p95}ms p99={p99}ms mem_diff_kb={diff_kb}"
        )
        assert app_engine.active_lock_count == 0
        assert exec_engine.active_lock_count == 0
