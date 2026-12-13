"""Phase 9 Step 4: Approval & Execution Concurrency Stress Tests."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from src.approvals.catalog import ActionType, ResourceType, RiskTier
from src.approvals.engine import ApprovalEngineError, HumanInTheLoopApprovalEngine
from src.approvals.repository import InMemoryApprovalRepository
from src.approvals.risk_policy_evaluator import DeterministicRiskPolicyEvaluator
from src.approvals.schemas import (
    ApprovalDecision,
    ApprovalStatus,
    compute_canonical_payload_hash,
)
from src.audit.service import AuditService, InMemoryAuditRepository
from src.execution.adapters import (
    AllowlistedAdapterRegistry,
    MockActionAdapter,
    MockAdapterResult,
)
from src.execution.engine import ControlledActionExecutionEngine, ExecutionEngineError
from src.execution.repository import InMemoryExecutionRepository
from src.execution.schemas import (
    ActionExecutionRequest,
    ActionProposal,
    ExecutionStatus,
    VerificationStatus,
)
from src.execution.verifier import (
    DeterministicVerificationEngine,
    InMemoryVerificationRepository,
)
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName

_NOW = datetime(2026, 12, 13, 21, 0, 0, tzinfo=UTC)


def _identity(
    role: DashboardRole = DashboardRole.RISK_ANALYST,
    scope: DataScope = DataScope.RISK_SCOPE,
    account_status: str = "active",
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-p9-conc",
        authorized_scope=scope,
    )


def _proposal(identity: IdentityContext, idem_key: str) -> ActionProposal:
    params: dict[str, Any] = {
        "case_title": "Concurrency stress fraud case",
        "severity": "high",
        "suspect_transaction_ids": ["txn-c1"],
    }
    p_hash = compute_canonical_payload_hash(
        action_type=ActionType.CREATE_FRAUD_CASE,
        target_resource_type=ResourceType.FRAUD_CASE.value,
        target_resource_id=f"case-{idem_key}",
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
        target_resource_id=f"case-{idem_key}",
        proposed_parameters=params,
        description="Concurrency test action.",
        expected_outcome="Mock case created.",
        potential_impact="Mock only.",
        business_justification="Concurrency verification.",
        supporting_evidence=["txn-c1"],
        verification_criteria=["mock_case_created"],
        confidence_score=0.92,
        requires_human_approval=True,
        permitted_scope=identity.authorized_scope,
        requester_user_id=identity.user_id,
        requester_role=identity.role,
        idempotency_key=idem_key,
        payload_hash=p_hash,
        created_at=_NOW,
        expires_at=_NOW + timedelta(hours=12),
        correlation_id=f"corr-{idem_key}",
        is_mock=True,
    )


class _CountingAdapter(MockActionAdapter):
    def __init__(self) -> None:
        self.calls = 0

    async def execute(self, request: ActionExecutionRequest) -> MockAdapterResult:
        self.calls += 1
        await asyncio.sleep(0.01)
        return await super().execute(request)


class TestApprovalAndExecutionConcurrency:
    def setup_method(self) -> None:
        self.audit_repo = InMemoryAuditRepository()
        self.audit_svc = AuditService(repository=self.audit_repo)
        self.perm = PermissionEngine(audit_service=self.audit_svc)
        self.evaluator = DeterministicRiskPolicyEvaluator(permission_engine=self.perm)
        self.approval_repo = InMemoryApprovalRepository()
        self.execution_repo = InMemoryExecutionRepository()
        self.verif_repo = InMemoryVerificationRepository()
        self.adapter = _CountingAdapter()
        self.app_engine = HumanInTheLoopApprovalEngine(
            repository=self.approval_repo,
            policy_evaluator=self.evaluator,
            audit_service=self.audit_svc,
        )
        self.exec_engine = ControlledActionExecutionEngine(
            approval_repository=self.approval_repo,
            execution_repository=self.execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(adapter=self.adapter),
            policy_evaluator=self.evaluator,
            permission_engine=self.perm,
            verifier=DeterministicVerificationEngine(
                repository=self.verif_repo, audit_service=self.audit_svc
            ),
            audit_service=self.audit_svc,
        )

    @pytest.mark.asyncio
    async def test_simultaneous_approve_reject_race_exactly_one_wins(self) -> None:
        req = _identity()
        prop = _proposal(req, "idem-race-1")
        await self.app_engine.create_approval_request(proposal=prop, identity=req, now=_NOW)

        approvers = [_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE) for _ in range(10)]
        tasks = []
        for idx, appr in enumerate(approvers):
            status = ApprovalStatus.APPROVED if idx % 2 == 0 else ApprovalStatus.REJECTED
            tasks.append(
                self.app_engine.submit_decision(
                    decision=ApprovalDecision(
                        action_id=prop.action_id,
                        decision=status,
                        approver_user_id=appr.user_id,
                        expected_payload_hash=prop.payload_hash,
                        decided_at=_NOW + timedelta(minutes=1),
                        rejection_reason=(
                            "Concurrent reject." if status == ApprovalStatus.REJECTED else None
                        ),
                        correlation_id=prop.correlation_id,
                    ),
                    approver_identity=appr,
                )
            )
        results = await asyncio.gather(*tasks, return_exceptions=True)
        winners = [r for r in results if not isinstance(r, BaseException)]
        conflicts = [
            r for r in results
            if isinstance(r, ApprovalEngineError) and r.reason_code == "approval_already_decided"
        ]
        assert len(winners) == 1
        assert len(conflicts) == 9
        assert self.app_engine.active_lock_count == 0

    @pytest.mark.asyncio
    async def test_concurrent_execution_same_action_runs_adapter_once(self) -> None:
        req = _identity()
        appr = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(req, "idem-exec-race-1")
        await self.app_engine.create_approval_request(proposal=prop, identity=req, now=_NOW)
        await self.app_engine.submit_decision(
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

        outcomes = await asyncio.gather(
            *[
                self.exec_engine.execute_approved_action(
                    action_id=prop.action_id,
                    executor_identity=req,
                    requester_identity=req,
                    now=_NOW + timedelta(minutes=2),
                )
                for _ in range(12)
            ]
        )
        assert self.adapter.calls == 1
        assert len({o.execution_id for o in outcomes}) == 1
        assert all(o.status == ExecutionStatus.COMPLETED for o in outcomes)
        assert all(o.verification_status == VerificationStatus.VERIFIED for o in outcomes)
        assert self.exec_engine.active_lock_count == 0

    @pytest.mark.asyncio
    async def test_idempotency_conflict_expired_tampered_and_revoked_permission(self) -> None:
        req = _identity()
        appr = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)

        # Identical idempotency key with conflicting payload -> 409
        p1 = _proposal(req, "idem-conflict-key")
        await self.app_engine.create_approval_request(proposal=p1, identity=req, now=_NOW)
        p2 = _proposal(req, "idem-conflict-key").model_copy(
            update={"target_resource_id": "case-different"}
        )
        with pytest.raises(ApprovalEngineError) as exc_idem:
            await self.app_engine.create_approval_request(proposal=p2, identity=req, now=_NOW)
        assert exc_idem.value.reason_code == "idempotency_conflict"

        # Expired approval cannot execute
        p_exp = _proposal(req, "idem-exp-conc")
        await self.app_engine.create_approval_request(proposal=p_exp, identity=req, now=_NOW)
        await self.app_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=p_exp.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=appr.user_id,
                expected_payload_hash=p_exp.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=p_exp.correlation_id,
            ),
            approver_identity=appr,
        )
        with pytest.raises(ExecutionEngineError) as exc_exp:
            await self.exec_engine.execute_approved_action(
                action_id=p_exp.action_id,
                executor_identity=req,
                requester_identity=req,
                now=_NOW + timedelta(hours=13),
            )
        assert exc_exp.value.reason_code == "approval_expired"

        # Permission revocation (inactive status) before execution blocks execution
        revoked_req = req.model_copy(update={"account_status": "suspended"})
        with pytest.raises(ExecutionEngineError) as exc_rev:
            await self.exec_engine.execute_approved_action(
                action_id=p_exp.action_id,
                executor_identity=req,
                requester_identity=revoked_req,
                now=_NOW + timedelta(minutes=5),
            )
        assert exc_rev.value.reason_code == "inactive_requester"

    @pytest.mark.asyncio
    async def test_concurrent_distinct_actions_and_lock_cleanup(self) -> None:
        req = _identity()
        appr = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        proposals = [_proposal(req, f"idem-batch-{i}") for i in range(25)]

        await asyncio.gather(
            *[
                self.app_engine.create_approval_request(proposal=p, identity=req, now=_NOW)
                for p in proposals
            ]
        )
        await asyncio.gather(
            *[
                self.app_engine.submit_decision(
                    decision=ApprovalDecision(
                        action_id=p.action_id,
                        decision=ApprovalStatus.APPROVED,
                        approver_user_id=appr.user_id,
                        expected_payload_hash=p.payload_hash,
                        decided_at=_NOW + timedelta(minutes=1),
                        correlation_id=p.correlation_id,
                    ),
                    approver_identity=appr,
                )
                for p in proposals
            ]
        )
        outcomes = await asyncio.gather(
            *[
                self.exec_engine.execute_approved_action(
                    action_id=p.action_id,
                    executor_identity=req,
                    requester_identity=req,
                    now=_NOW + timedelta(minutes=2),
                )
                for p in proposals
            ]
        )
        assert len(outcomes) == 25
        assert all(o.status == ExecutionStatus.COMPLETED for o in outcomes)
        assert self.adapter.calls == 25
        assert self.app_engine.active_lock_count == 0
        assert self.exec_engine.active_lock_count == 0
