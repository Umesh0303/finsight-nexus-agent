"""Tests for Phase 8 Step 5: Human-in-the-Loop Approval Engine."""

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
from src.audit.models import AuditEventType
from src.audit.service import AuditService, InMemoryAuditRepository
from src.execution.schemas import ActionProposal
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.schemas.tasks import AgentName

_NOW = datetime(2026, 12, 13, 16, 0, 0, tzinfo=UTC)


def _identity(
    role: DashboardRole = DashboardRole.ADMIN,
    scope: DataScope = DataScope.ADMIN_SCOPE,
    account_status: str = "active",
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-step5-001",
        authorized_scope=scope,
    )


def _proposal(
    *,
    identity: IdentityContext,
    action_type: ActionType = ActionType.CREATE_FRAUD_CASE,
    risk_tier: RiskTier = RiskTier.TIER_2_SENSITIVE,
    source_agent: AgentName = AgentName.SHERLOCK,
    resource_type: ResourceType = ResourceType.FRAUD_CASE,
    resource_id: str = "case-501",
    params: dict[str, Any] | None = None,
    ttl_hours: int = 12,
    idem_key: str = "idem-step5-001",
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
        correlation_id="corr-step5-01",
        action_type=action_type,
        risk_tier=risk_tier,
        description="Create fraud case.",
        business_justification="Validated anomaly evidence.",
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
        expected_outcome="Case opened.",
        potential_impact="Internal ticket only.",
        verification_criteria=["case_record_created"],
        created_at=_NOW,
        expires_at=_NOW + timedelta(hours=ttl_hours),
        is_mock=True,
    )


class TestHumanInTheLoopApprovalEngine:
    def setup_method(self) -> None:
        self.repo = InMemoryApprovalRepository()
        self.audit_repo = InMemoryAuditRepository()
        self.audit = AuditService(repository=self.audit_repo)
        self.evaluator = DeterministicRiskPolicyEvaluator()
        self.engine = HumanInTheLoopApprovalEngine(
            repository=self.repo,
            policy_evaluator=self.evaluator,
            audit_service=self.audit,
        )

    @pytest.mark.asyncio
    async def test_create_approve_and_replay_protection(self) -> None:
        requester = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        approver = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(identity=requester)

        created = await self.engine.create_approval_request(
            proposal=prop, identity=requester, now=_NOW
        )
        assert created.status == ApprovalStatus.PENDING_APPROVAL

        # Duplicate create_approval_request is idempotent
        created_again = await self.engine.create_approval_request(
            proposal=prop, identity=requester, now=_NOW
        )
        assert created_again.approval_id == created.approval_id

        # Approve by distinct peer admin
        approved = await self.engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop.payload_hash,
                decided_at=_NOW + timedelta(minutes=5),
                correlation_id=prop.correlation_id,
            ),
            approver_identity=approver,
        )
        assert approved.status == ApprovalStatus.APPROVED
        assert approved.approver_user_id == approver.user_id

        # Replay decision on already approved request -> 409 conflict
        with pytest.raises(ApprovalEngineError) as exc_replay:
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=approver.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=6),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=approver,
            )
        assert exc_replay.value.reason_code == "approval_already_decided"
        assert exc_replay.value.status_code == 409

        events = await self.audit_repo.query_events()
        assert [e.event_type for e in events] == [
            AuditEventType.ACTION_POLICY_DENIED,
            AuditEventType.ACTION_APPROVED,
            AuditEventType.APPROVAL_REQUESTED,
        ]

    @pytest.mark.asyncio
    async def test_approval_visibility_requires_requester_decider_or_eligible_pending_reviewer(
        self,
    ) -> None:
        requester = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
        reviewer = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
        unrelated_peer = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
        cross_scope_user = _identity(
            DashboardRole.RISK_ANALYST,
            DataScope.RISK_SCOPE,
        )
        proposal = _proposal(
            identity=requester,
            action_type=ActionType.GENERATE_BUSINESS_REPORT,
            risk_tier=RiskTier.TIER_1_LOW,
            source_agent=AgentName.ATLAS,
            resource_type=ResourceType.BUSINESS_REPORT,
            resource_id="biz-rep-501",
            params={
                "report_scope": "segment",
                "period_label": "2026-Q4",
                "include_sections": ["kpi_summary"],
            },
            idem_key="idem-step5-visibility",
        )
        await self.engine.create_approval_request(
            proposal=proposal,
            identity=requester,
            now=_NOW,
        )

        assert (
            await self.engine.get_approval(
                action_id=proposal.action_id,
                caller_identity=reviewer,
            )
        )[0] == proposal
        assert await self.engine.list_approvals_for_task(
            task_id=proposal.task_id,
            caller_identity=requester,
        )

        with pytest.raises(ApprovalEngineError) as exc_info:
            await self.engine.get_approval(
                action_id=proposal.action_id,
                caller_identity=cross_scope_user,
            )
        assert exc_info.value.reason_code == "cross_scope_access_denied"

        approved = await self.engine.submit_decision(
            decision=ApprovalDecision(
                action_id=proposal.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=reviewer.user_id,
                expected_payload_hash=proposal.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=proposal.correlation_id,
            ),
            approver_identity=reviewer,
        )
        assert approved.approver_user_id == reviewer.user_id

        for caller in (requester, reviewer):
            await self.engine.get_approval(
                action_id=proposal.action_id,
                caller_identity=caller,
            )
        with pytest.raises(ApprovalEngineError) as exc_info:
            await self.engine.get_approval(
                action_id=proposal.action_id,
                caller_identity=unrelated_peer,
            )
        assert exc_info.value.reason_code == "cross_scope_access_denied"
        assert await self.engine.list_approvals_for_task(
            task_id=proposal.task_id,
            caller_identity=unrelated_peer,
        ) == []

    @pytest.mark.asyncio
    async def test_self_approval_and_unauthorized_approver_rejected(self) -> None:
        requester = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(identity=requester)
        await self.engine.create_approval_request(proposal=prop, identity=requester, now=_NOW)

        # Self-approval prohibited
        with pytest.raises(ApprovalEngineError) as exc_self:
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=requester.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=requester,
            )
        assert exc_self.value.reason_code == "self_approval_prohibited"
        assert exc_self.value.status_code == 403

        # Cross-scope business_analyst denied
        biz = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
        with pytest.raises(ApprovalEngineError) as exc_cross:
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=biz.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=biz,
            )
        assert exc_cross.value.reason_code == "unauthorized_approver_role"

        # Customer denied
        cust = _identity(DashboardRole.CUSTOMER, DataScope.NONE)
        with pytest.raises(ApprovalEngineError) as exc_cust:
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=cust.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=cust,
            )
        assert exc_cust.value.reason_code == "unauthorized_approver"

    @pytest.mark.asyncio
    async def test_expiration_payload_tampering_rejection_and_cancel(self) -> None:
        requester = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        approver = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)

        # Expiration test
        p_exp = _proposal(identity=requester, idem_key="idem-step5-exp")
        await self.engine.create_approval_request(proposal=p_exp, identity=requester, now=_NOW)
        with pytest.raises(ApprovalEngineError) as exc_exp:
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=p_exp.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=approver.user_id,
                    expected_payload_hash=p_exp.payload_hash,
                    decided_at=_NOW + timedelta(hours=12),
                    correlation_id=p_exp.correlation_id,
                ),
                approver_identity=approver,
            )
        assert exc_exp.value.reason_code == "approval_expired"
        assert exc_exp.value.status_code == 410

        # Payload hash tamper test
        p_tamper = _proposal(identity=requester, idem_key="idem-step5-tamper")
        await self.engine.create_approval_request(proposal=p_tamper, identity=requester, now=_NOW)
        with pytest.raises(ApprovalEngineError) as exc_hash:
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=p_tamper.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=approver.user_id,
                    expected_payload_hash="f" * 64,
                    decided_at=_NOW + timedelta(minutes=2),
                    correlation_id=p_tamper.correlation_id,
                ),
                approver_identity=approver,
            )
        assert exc_hash.value.reason_code == "payload_hash_mismatch"
        assert exc_hash.value.status_code == 409

        # Rejection & cross-scope get_approval test
        rejected = await self.engine.submit_decision(
            decision=ApprovalDecision(
                action_id=p_tamper.action_id,
                decision=ApprovalStatus.REJECTED,
                approver_user_id=approver.user_id,
                expected_payload_hash=p_tamper.payload_hash,
                decided_at=_NOW + timedelta(minutes=3),
                rejection_reason="False positive after manual review.",
                correlation_id=p_tamper.correlation_id,
            ),
            approver_identity=approver,
        )
        assert rejected.status == ApprovalStatus.REJECTED

        biz = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
        with pytest.raises(ApprovalEngineError) as exc_get:
            await self.engine.get_approval(action_id=p_tamper.action_id, caller_identity=biz)
        assert exc_get.value.reason_code == "cross_scope_access_denied"

        # Cancel pending approval
        p_cancel = _proposal(identity=requester, idem_key="idem-step5-cancel")
        await self.engine.create_approval_request(proposal=p_cancel, identity=requester, now=_NOW)
        cancelled = await self.engine.cancel_approval_request(
            action_id=p_cancel.action_id, actor_identity=requester
        )
        assert cancelled.status == ApprovalStatus.CANCELLED

    @pytest.mark.asyncio
    async def test_concurrent_decisions_only_one_succeeds(self) -> None:
        requester = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        approver1 = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        approver2 = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(identity=requester, idem_key="idem-step5-conc")
        await self.engine.create_approval_request(proposal=prop, identity=requester, now=_NOW)

        d1 = ApprovalDecision(
            action_id=prop.action_id,
            decision=ApprovalStatus.APPROVED,
            approver_user_id=approver1.user_id,
            expected_payload_hash=prop.payload_hash,
            decided_at=_NOW + timedelta(minutes=2),
            correlation_id=prop.correlation_id,
        )
        d2 = ApprovalDecision(
            action_id=prop.action_id,
            decision=ApprovalStatus.REJECTED,
            approver_user_id=approver2.user_id,
            expected_payload_hash=prop.payload_hash,
            decided_at=_NOW + timedelta(minutes=2),
            rejection_reason="Conflicting concurrent decision.",
            correlation_id=prop.correlation_id,
        )
        results = await asyncio.gather(
            self.engine.submit_decision(decision=d1, approver_identity=approver1),
            self.engine.submit_decision(decision=d2, approver_identity=approver2),
            return_exceptions=True,
        )
        successes = [r for r in results if not isinstance(r, BaseException)]
        failures = [r for r in results if isinstance(r, ApprovalEngineError)]
        assert len(successes) == 1
        assert len(failures) == 1
        assert failures[0].reason_code == "approval_already_decided"
        assert self.engine.active_lock_count == 0

    @pytest.mark.asyncio
    async def test_denial_audit_events_resilience_and_bounded_locks(self) -> None:
        requester = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        approver = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(identity=requester, idem_key="idem-step5-denial-audit")
        await self.engine.create_approval_request(proposal=prop, identity=requester, now=_NOW)

        # Self-approval denial writes audit event
        with pytest.raises(ApprovalEngineError) as exc_self:
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=requester.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=requester,
            )
        assert exc_self.value.reason_code == "self_approval_prohibited"

        # Unauthorized approver denial writes audit event
        cust = _identity(DashboardRole.CUSTOMER, DataScope.NONE)
        with pytest.raises(ApprovalEngineError):
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=cust.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=cust,
            )

        # Hash mismatch denial writes audit event
        with pytest.raises(ApprovalEngineError):
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=approver.user_id,
                    expected_payload_hash="e" * 64,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=approver,
            )

        events = await self.audit.repository.query_events(limit=20)
        denial_reasons = {
            e.reason_code
            for e in events
            if e.event_type == AuditEventType.ACTION_POLICY_DENIED.value
        }
        assert "self_approval_prohibited" in denial_reasons
        assert "unauthorized_approver" in denial_reasons
        assert "payload_hash_mismatch" in denial_reasons

        # Audit sink failure on denial does not mask ApprovalEngineError
        class _BrokenAuditRepo(InMemoryAuditRepository):
            async def save_event(self, event: Any) -> None:
                raise RuntimeError("audit sink offline")

        broken_engine = HumanInTheLoopApprovalEngine(
            repository=self.repo,
            policy_evaluator=self.evaluator,
            audit_service=AuditService(repository=_BrokenAuditRepo()),
        )
        with pytest.raises(ApprovalEngineError) as exc_broken:
            await broken_engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=requester.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=requester,
            )
        assert exc_broken.value.reason_code == "self_approval_prohibited"

        # Bounded lock cleanup across 25 distinct actions
        for idx in range(25):
            p = _proposal(identity=requester, idem_key=f"idem-step5-lock-{idx}")
            await self.engine.create_approval_request(proposal=p, identity=requester, now=_NOW)
            await self.engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=p.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=approver.user_id,
                    expected_payload_hash=p.payload_hash,
                    decided_at=_NOW + timedelta(minutes=2),
                    correlation_id=p.correlation_id,
                ),
                approver_identity=approver,
            )
        assert self.engine.active_lock_count == 0
