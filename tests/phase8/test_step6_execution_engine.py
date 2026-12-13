"""Tests for Phase 8 Step 6: Controlled Action Execution Engine."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from src.api.exceptions import AuthorizationError
from src.approvals.catalog import ActionType, ExecutionMode, ResourceType, RiskTier
from src.approvals.engine import HumanInTheLoopApprovalEngine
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

_NOW = datetime(2026, 12, 13, 17, 0, 0, tzinfo=UTC)


def _identity(
    role: DashboardRole = DashboardRole.RISK_ANALYST,
    scope: DataScope = DataScope.RISK_SCOPE,
    account_status: str = "active",
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-step6-001",
        authorized_scope=scope,
    )


def _proposal(
    *,
    identity: IdentityContext,
    action_type: ActionType = ActionType.CREATE_FRAUD_CASE,
    risk_tier: RiskTier = RiskTier.TIER_2_SENSITIVE,
    source_agent: AgentName = AgentName.SHERLOCK,
    resource_type: ResourceType = ResourceType.FRAUD_CASE,
    resource_id: str = "case-601",
    params: dict[str, Any] | None = None,
    ttl_hours: int = 12,
    idem_key: str = "idem-step6-001",
) -> ActionProposal:
    payload = params if params is not None else {
        "case_title": "Velocity anomaly cluster",
        "severity": "high",
        "suspect_transaction_ids": ["txn-1"],
    }
    p_hash = compute_canonical_payload_hash(
        action_type=action_type,
        target_resource_type=resource_type.value,
        target_resource_id=resource_id,
        permitted_scope=identity.authorized_scope,
        payload=payload,
    )
    return ActionProposal(
        action_id=uuid4(),
        task_id=uuid4(),
        correlation_id="corr-step6-01",
        action_type=action_type,
        risk_tier=risk_tier,
        description="Execute test action.",
        business_justification="Validated evidence.",
        source_agent=source_agent,
        supporting_evidence=["ev-1"],
        target_resource_type=resource_type,
        target_resource_id=resource_id,
        permitted_scope=identity.authorized_scope,
        proposed_parameters=payload,
        requester_user_id=identity.user_id,
        requester_role=identity.role,
        idempotency_key=idem_key,
        payload_hash=p_hash,
        expected_outcome="Executed.",
        potential_impact="Mock only.",
        verification_criteria=["artifact_created"],
        created_at=_NOW,
        expires_at=_NOW + timedelta(hours=ttl_hours),
        is_mock=True,
    )


class _CountingMockAdapter(MockActionAdapter):
    def __init__(self) -> None:
        self.calls = 0

    async def execute(self, request: ActionExecutionRequest) -> MockAdapterResult:
        self.calls += 1
        await asyncio.sleep(0.02)
        return await super().execute(request)


class _FailingAdapter:
    async def execute(self, request: ActionExecutionRequest) -> MockAdapterResult:
        raise RuntimeError("simulated mock adapter failure")


class TestControlledActionExecutionEngine:
    def setup_method(self) -> None:
        self.approval_repo = InMemoryApprovalRepository()
        self.execution_repo = InMemoryExecutionRepository()
        self.audit_repo = InMemoryAuditRepository()
        self.audit = AuditService(repository=self.audit_repo)
        self.perm_engine = PermissionEngine(audit_service=self.audit)
        self.evaluator = DeterministicRiskPolicyEvaluator(permission_engine=self.perm_engine)
        self.approval_engine = HumanInTheLoopApprovalEngine(
            repository=self.approval_repo,
            policy_evaluator=self.evaluator,
            audit_service=self.audit,
        )
        self.counting_adapter = _CountingMockAdapter()
        self.exec_engine = ControlledActionExecutionEngine(
            approval_repository=self.approval_repo,
            execution_repository=self.execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(adapter=self.counting_adapter),
            policy_evaluator=self.evaluator,
            permission_engine=self.perm_engine,
            audit_service=self.audit,
        )

    @pytest.mark.asyncio
    async def test_requires_approval_and_blocks_expired_and_unauthorized_executors(self) -> None:
        req_user = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        approver = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(identity=req_user)
        await self.approval_engine.create_approval_request(
            proposal=prop, identity=req_user, now=_NOW
        )

        # Unapproved proposal cannot execute
        with pytest.raises(ExecutionEngineError) as exc_unapproved:
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=req_user,
                requester_identity=req_user,
                now=_NOW,
            )
        assert exc_unapproved.value.reason_code == "approval_required"
        assert exc_unapproved.value.status_code == 409

        # Approve
        await self.approval_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=prop.correlation_id,
            ),
            approver_identity=approver,
        )

        # Customer denied
        cust = _identity(DashboardRole.CUSTOMER, DataScope.NONE)
        with pytest.raises(ExecutionEngineError) as exc_cust:
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=cust,
                requester_identity=req_user,
                now=_NOW + timedelta(minutes=2),
            )
        assert exc_cust.value.reason_code == "unauthorized_executor"

        # Cross-scope business_analyst denied
        biz = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
        with pytest.raises(ExecutionEngineError) as exc_scope:
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=biz,
                requester_identity=req_user,
                now=_NOW + timedelta(minutes=2),
            )
        assert exc_scope.value.reason_code == "executor_scope_mismatch"

        # Expired approval denied
        with pytest.raises(ExecutionEngineError) as exc_exp:
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=req_user,
                requester_identity=req_user,
                now=_NOW + timedelta(hours=13),
            )
        assert exc_exp.value.reason_code == "approval_expired"
        assert exc_exp.value.status_code == 410

    @pytest.mark.asyncio
    async def test_concurrent_execution_idempotent_single_adapter_call(self) -> None:
        req_user = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        approver = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        prop = _proposal(identity=req_user, idem_key="idem-step6-conc")
        await self.approval_engine.create_approval_request(
            proposal=prop, identity=req_user, now=_NOW
        )
        await self.approval_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=prop.correlation_id,
            ),
            approver_identity=approver,
        )

        o1, o2 = await asyncio.gather(
            self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=req_user,
                requester_identity=req_user,
                now=_NOW + timedelta(minutes=2),
            ),
            self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=req_user,
                requester_identity=req_user,
                now=_NOW + timedelta(minutes=2),
            ),
        )
        assert self.counting_adapter.calls == 1
        assert o1.execution_id == o2.execution_id
        assert o1.is_mock is True
        assert o1.execution_mode == ExecutionMode.MOCK_ADAPTER
        assert o1.status == ExecutionStatus.VERIFICATION_REQUIRED
        assert o1.verification_status == VerificationStatus.AMBIGUOUS

    @pytest.mark.asyncio
    async def test_adapter_failure_records_failed_outcome(self) -> None:
        req_user = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        approver = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(identity=req_user, idem_key="idem-step6-fail")
        await self.approval_engine.create_approval_request(
            proposal=prop, identity=req_user, now=_NOW
        )
        await self.approval_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=prop.correlation_id,
            ),
            approver_identity=approver,
        )

        failing_engine = ControlledActionExecutionEngine(
            approval_repository=self.approval_repo,
            execution_repository=self.execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(adapter=_FailingAdapter()),
            policy_evaluator=self.evaluator,
            permission_engine=self.perm_engine,
            audit_service=self.audit,
        )
        outcome = await failing_engine.execute_approved_action(
            action_id=prop.action_id,
            executor_identity=req_user,
            requester_identity=req_user,
            now=_NOW + timedelta(minutes=2),
        )
        assert outcome.status == ExecutionStatus.FAILED
        assert outcome.failure_reason is not None
        assert outcome.is_mock is True

    @pytest.mark.asyncio
    async def test_requester_revalidation_fail_closed_cases(self) -> None:
        req_user = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        approver = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(identity=req_user, idem_key="idem-step6-req-check")
        await self.approval_engine.create_approval_request(
            proposal=prop, identity=req_user, now=_NOW
        )
        await self.approval_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=prop.correlation_id,
            ),
            approver_identity=approver,
        )

        # Missing requester_identity fails closed
        with pytest.raises(ExecutionEngineError) as exc_missing:
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=approver,
                requester_identity=None,
                now=_NOW + timedelta(minutes=2),
            )
        assert exc_missing.value.reason_code == "missing_requester_identity"
        assert exc_missing.value.status_code == 403

        # Substituted user_id fails closed
        other_risk = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        with pytest.raises(ExecutionEngineError) as exc_sub:
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=approver,
                requester_identity=other_risk,
                now=_NOW + timedelta(minutes=2),
            )
        assert exc_sub.value.reason_code == "requester_identity_mismatch"

        # Inactive requester fails closed
        inactive_req = IdentityContext(
            user_id=req_user.user_id,
            role=DashboardRole.RISK_ANALYST,
            account_status="suspended",
            request_id="req-inactive",
            authorized_scope=DataScope.RISK_SCOPE,
        )
        with pytest.raises(ExecutionEngineError) as exc_inactive:
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=approver,
                requester_identity=inactive_req,
                now=_NOW + timedelta(minutes=2),
            )
        assert exc_inactive.value.reason_code == "inactive_requester"

        # Changed role fails closed
        changed_role = IdentityContext(
            user_id=req_user.user_id,
            role=DashboardRole.BUSINESS_ANALYST,
            account_status="active",
            request_id="req-role-changed",
            authorized_scope=DataScope.BUSINESS_SCOPE,
        )
        with pytest.raises(ExecutionEngineError) as exc_role:
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=approver,
                requester_identity=changed_role,
                now=_NOW + timedelta(minutes=2),
            )
        assert exc_role.value.reason_code == "requester_role_mismatch"

        # Changed scope fails closed
        changed_scope = IdentityContext(
            user_id=req_user.user_id,
            role=DashboardRole.RISK_ANALYST,
            account_status="active",
            request_id="req-scope-changed",
            authorized_scope=DataScope.BUSINESS_SCOPE,
        )
        with pytest.raises(ExecutionEngineError) as exc_scope:
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=approver,
                requester_identity=changed_scope,
                now=_NOW + timedelta(minutes=2),
            )
        assert exc_scope.value.reason_code == "requester_scope_mismatch"

        # PermissionEngine denial on requester fails closed
        class _DenyRequesterPermEngine(PermissionEngine):
            async def authorize_agent(
                self,
                *,
                identity: IdentityContext,
                agent: AgentName,
                issued_by: Any = "api_gateway",
            ) -> Any:
                if identity.user_id == req_user.user_id:
                    raise AuthorizationError(
                        "simulated permission revocation",
                        error_code="requester_permission_revoked",
                    )
                return await super().authorize_agent(
                    identity=identity,
                    agent=agent,
                    issued_by=issued_by,
                )

        denying_engine = ControlledActionExecutionEngine(
            approval_repository=self.approval_repo,
            execution_repository=self.execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(adapter=self.counting_adapter),
            policy_evaluator=self.evaluator,
            permission_engine=_DenyRequesterPermEngine(audit_service=self.audit),
            audit_service=self.audit,
        )
        with pytest.raises(ExecutionEngineError) as exc_perm:
            await denying_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=approver,
                requester_identity=req_user,
                now=_NOW + timedelta(minutes=2),
            )
        assert exc_perm.value.reason_code == "permission_engine_denied"
        assert self.counting_adapter.calls == 0

    @pytest.mark.asyncio
    async def test_post_execution_verification_persistence_and_failure_mode(self) -> None:
        req_user = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        approver = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(identity=req_user, idem_key="idem-step6-verify-persist")
        await self.approval_engine.create_approval_request(
            proposal=prop, identity=req_user, now=_NOW
        )
        await self.approval_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=prop.correlation_id,
            ),
            approver_identity=approver,
        )

        verif_repo = InMemoryVerificationRepository()
        post_verifier = DeterministicVerificationEngine(
            repository=verif_repo,
            audit_service=self.audit,
        )
        verified_engine = ControlledActionExecutionEngine(
            approval_repository=self.approval_repo,
            execution_repository=self.execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(adapter=self.counting_adapter),
            policy_evaluator=self.evaluator,
            permission_engine=self.perm_engine,
            verifier=post_verifier,
            audit_service=self.audit,
        )
        outcome = await verified_engine.execute_approved_action(
            action_id=prop.action_id,
            executor_identity=req_user,
            requester_identity=req_user,
            now=_NOW + timedelta(minutes=2),
        )
        assert outcome.status == ExecutionStatus.COMPLETED
        assert outcome.verification_status == VerificationStatus.VERIFIED
        saved_verif = await verif_repo.get_by_execution_id(outcome.execution_id)
        assert saved_verif is not None
        assert saved_verif.result.verification_status == VerificationStatus.VERIFIED
        assert saved_verif.action_id == prop.action_id

        # Idempotent save on identical record; conflict raises ValueError
        await verif_repo.save(saved_verif)
        conflicting = saved_verif.model_copy(
            update={
                "result": saved_verif.result.model_copy(
                    update={"verification_status": VerificationStatus.FAILED}
                )
            }
        )
        with pytest.raises(ValueError, match="Conflicting verification record"):
            await verif_repo.save(conflicting)

        # Verification persistence failure fails closed
        class _FailingVerifRepo(InMemoryVerificationRepository):
            async def save(self, record: Any) -> None:
                raise RuntimeError("db write failed")

        prop2 = _proposal(identity=req_user, idem_key="idem-step6-verify-fail")
        await self.approval_engine.create_approval_request(
            proposal=prop2, identity=req_user, now=_NOW
        )
        await self.approval_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop2.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop2.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=prop2.correlation_id,
            ),
            approver_identity=approver,
        )
        failing_verif_engine = ControlledActionExecutionEngine(
            approval_repository=self.approval_repo,
            execution_repository=self.execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(adapter=self.counting_adapter),
            policy_evaluator=self.evaluator,
            permission_engine=self.perm_engine,
            verifier=DeterministicVerificationEngine(
                repository=_FailingVerifRepo(),
                audit_service=self.audit,
            ),
            audit_service=self.audit,
        )
        fail_outcome = await failing_verif_engine.execute_approved_action(
            action_id=prop2.action_id,
            executor_identity=req_user,
            requester_identity=req_user,
            now=_NOW + timedelta(minutes=2),
        )
        assert fail_outcome.status == ExecutionStatus.FAILED
        assert fail_outcome.verification_status == VerificationStatus.FAILED
        assert fail_outcome.failure_reason is not None
        assert "Verification persistence or audit failed" in fail_outcome.failure_reason

    @pytest.mark.asyncio
    async def test_denial_audit_resilience_and_bounded_lock_cleanup(self) -> None:
        req_user = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        approver = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)

        # Denial audit emitted for missing requester
        prop = _proposal(identity=req_user, idem_key="idem-step6-audit-denial")
        await self.approval_engine.create_approval_request(
            proposal=prop, identity=req_user, now=_NOW
        )
        await self.approval_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=prop.correlation_id,
            ),
            approver_identity=approver,
        )
        with pytest.raises(ExecutionEngineError):
            await self.exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=approver,
                requester_identity=None,
                now=_NOW + timedelta(minutes=2),
            )
        events = await self.audit.repository.query_events(limit=10)
        assert any(
            e.event_type == "action_execution_failed"
            and e.access_decision == "DENY"
            and e.reason_code == "missing_requester_identity"
            for e in events
        )

        # Audit failure during denial does not mask ExecutionEngineError
        class _BrokenAuditRepo(InMemoryAuditRepository):
            async def save_event(self, event: Any) -> None:
                raise RuntimeError("audit sink offline")

        broken_audit_engine = ControlledActionExecutionEngine(
            approval_repository=self.approval_repo,
            execution_repository=self.execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(adapter=self.counting_adapter),
            policy_evaluator=self.evaluator,
            permission_engine=self.perm_engine,
            audit_service=AuditService(repository=_BrokenAuditRepo()),
        )
        with pytest.raises(ExecutionEngineError) as exc_broken:
            await broken_audit_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=approver,
                requester_identity=None,
                now=_NOW + timedelta(minutes=2),
            )
        assert exc_broken.value.reason_code == "missing_requester_identity"

        # Bounded lock cleanup across 25 distinct actions
        for idx in range(25):
            p = _proposal(identity=req_user, idem_key=f"idem-step6-lock-{idx}")
            await self.approval_engine.create_approval_request(
                proposal=p, identity=req_user, now=_NOW
            )
            await self.approval_engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=p.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=approver.user_id,
                    expected_payload_hash=p.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=p.correlation_id,
                ),
                approver_identity=approver,
            )
            await self.exec_engine.execute_approved_action(
                action_id=p.action_id,
                executor_identity=req_user,
                requester_identity=req_user,
                now=_NOW + timedelta(minutes=2),
            )
        assert self.exec_engine.active_lock_count == 0
