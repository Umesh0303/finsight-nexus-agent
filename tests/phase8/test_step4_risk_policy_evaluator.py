"""Tests for Phase 8 Step 4: Deterministic Risk & Policy Evaluator."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from src.api.exceptions import AuthorizationError
from src.approvals.catalog import (
    ActionType,
    ResourceType,
    RestrictedActionCategory,
    RiskTier,
)
from src.approvals.risk_policy_evaluator import (
    DeterministicRiskPolicyEvaluator,
    PolicyEvaluationRequest,
    PolicyEvaluationStatus,
)
from src.approvals.schemas import compute_canonical_payload_hash
from src.audit.service import AuditService, InMemoryAuditRepository
from src.execution.schemas import ActionProposal
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName

_NOW = datetime(2026, 12, 13, 15, 0, 0, tzinfo=UTC)


def _identity(
    role: DashboardRole = DashboardRole.RISK_ANALYST,
    scope: DataScope = DataScope.RISK_SCOPE,
    account_status: str = "active",
    user_id: UUID | None = None,
) -> IdentityContext:
    return IdentityContext(
        user_id=user_id or uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-step4-001",
        authorized_scope=scope,
    )


def _proposal(
    *,
    identity: IdentityContext,
    action_type: ActionType = ActionType.CREATE_FRAUD_CASE,
    risk_tier: RiskTier = RiskTier.TIER_2_SENSITIVE,
    source_agent: AgentName = AgentName.SHERLOCK,
    resource_type: ResourceType = ResourceType.FRAUD_CASE,
    resource_id: str = "case-001",
    params: dict[str, Any] | None = None,
    ttl_hours: int = 12,
    is_mock: bool = True,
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
        correlation_id="corr-step4-01",
        action_type=action_type,
        risk_tier=risk_tier,
        description="Proposed action.",
        business_justification="Validated evidence supports action.",
        source_agent=source_agent,
        supporting_evidence=["ev-1"],
        target_resource_type=resource_type,
        target_resource_id=resource_id,
        permitted_scope=identity.authorized_scope,
        proposed_parameters=payload,
        requester_user_id=identity.user_id,
        requester_role=identity.role,
        idempotency_key="idem-step4-001",
        payload_hash=p_hash,
        expected_outcome="Action prepared.",
        potential_impact="No funds modified.",
        verification_criteria=["record_created"],
        created_at=_NOW,
        expires_at=_NOW + timedelta(hours=ttl_hours),
        is_mock=is_mock,
    )


class TestDeterministicRiskPolicyEvaluator:
    def setup_method(self) -> None:
        self.evaluator = DeterministicRiskPolicyEvaluator()

    @pytest.mark.parametrize(
        (
            "action_type",
            "risk_tier",
            "source_agent",
            "resource_type",
            "role",
            "scope",
            "expected_ttl_hours",
            "expected_approvers",
        ),
        [
            (
                ActionType.GENERATE_FINANCIAL_REPORT,
                RiskTier.TIER_1_LOW,
                AgentName.FINN,
                ResourceType.FINANCIAL_REPORT,
                DashboardRole.BUSINESS_ANALYST,
                DataScope.BUSINESS_SCOPE,
                24,
                frozenset({DashboardRole.ADMIN, DashboardRole.BUSINESS_ANALYST}),
            ),
            (
                ActionType.GENERATE_BUSINESS_REPORT,
                RiskTier.TIER_1_LOW,
                AgentName.ATLAS,
                ResourceType.BUSINESS_REPORT,
                DashboardRole.BUSINESS_ANALYST,
                DataScope.BUSINESS_SCOPE,
                24,
                frozenset({DashboardRole.ADMIN, DashboardRole.BUSINESS_ANALYST}),
            ),
            (
                ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                RiskTier.TIER_2_SENSITIVE,
                AgentName.SHERLOCK,
                ResourceType.TRANSACTION,
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
                12,
                frozenset({DashboardRole.ADMIN, DashboardRole.RISK_ANALYST}),
            ),
            (
                ActionType.CREATE_FRAUD_CASE,
                RiskTier.TIER_2_SENSITIVE,
                AgentName.SHERLOCK,
                ResourceType.FRAUD_CASE,
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
                12,
                frozenset({DashboardRole.ADMIN, DashboardRole.RISK_ANALYST}),
            ),
            (
                ActionType.ESCALATE_ACCOUNT_REVIEW,
                RiskTier.TIER_2_SENSITIVE,
                AgentName.SHERLOCK,
                ResourceType.ACCOUNT,
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
                4,
                frozenset({DashboardRole.ADMIN, DashboardRole.RISK_ANALYST}),
            ),
        ],
    )
    def test_valid_tier1_and_tier2_actions_and_ttls(
        self,
        action_type: ActionType,
        risk_tier: RiskTier,
        source_agent: AgentName,
        resource_type: ResourceType,
        role: DashboardRole,
        scope: DataScope,
        expected_ttl_hours: int,
        expected_approvers: frozenset[DashboardRole],
    ) -> None:
        params_by_action: dict[ActionType, tuple[str, dict[str, Any]]] = {
            ActionType.GENERATE_FINANCIAL_REPORT: (
                "fin-rep-001",
                {
                    "report_scope": "portfolio",
                    "period_label": "2026-Q4",
                    "include_sections": ["cash_flow"],
                },
            ),
            ActionType.GENERATE_BUSINESS_REPORT: (
                "biz-rep-001",
                {
                    "report_scope": "merchant",
                    "period_label": "2026-12",
                    "include_sections": ["revenue"],
                },
            ),
            ActionType.FLAG_TRANSACTION_FOR_REVIEW: (
                "txn-001",
                {
                    "transaction_id": "txn-001",
                    "reason_code": "velocity_spike",
                    "severity": "high",
                },
            ),
            ActionType.CREATE_FRAUD_CASE: (
                "case-001",
                {
                    "case_title": "Velocity anomaly cluster",
                    "severity": "high",
                    "suspect_transaction_ids": ["txn-1"],
                },
            ),
            ActionType.ESCALATE_ACCOUNT_REVIEW: (
                "acc-001",
                {
                    "account_id": "acc-001",
                    "escalation_reason": "Risk score above threshold.",
                    "priority": "urgent",
                },
            ),
        }
        res_id, params = params_by_action[action_type]
        ident = _identity(role=role, scope=scope)
        prop = _proposal(
            identity=ident,
            action_type=action_type,
            risk_tier=risk_tier,
            source_agent=source_agent,
            resource_type=resource_type,
            resource_id=res_id,
            params=params,
            ttl_hours=expected_ttl_hours,
        )
        res = self.evaluator.evaluate(
            PolicyEvaluationRequest(proposal=prop, identity=ident, evaluated_at=_NOW)
        )
        assert res.status == PolicyEvaluationStatus.APPROVAL_REQUIRED
        assert res.policy_allowed is True
        assert res.approval_required is True
        assert res.authoritative_risk_tier == risk_tier
        assert res.approval_ttl == timedelta(hours=expected_ttl_hours)
        assert res.eligible_approver_roles == expected_approvers
        assert res.separation_of_duties_required is True
        assert res.is_mock is True

    def test_admin_authorization_and_role_scope_boundaries(self) -> None:
        admin = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop_admin = _proposal(
            identity=admin,
            action_type=ActionType.GENERATE_BUSINESS_REPORT,
            risk_tier=RiskTier.TIER_1_LOW,
            source_agent=AgentName.ATLAS,
            resource_type=ResourceType.BUSINESS_REPORT,
            resource_id="biz-rep-001",
            params={
                "report_scope": "merchant",
                "period_label": "2026-12",
                "include_sections": ["revenue"],
            },
            ttl_hours=24,
        )
        res_admin = self.evaluator.evaluate(
            PolicyEvaluationRequest(proposal=prop_admin, identity=admin, evaluated_at=_NOW)
        )
        assert res_admin.status == PolicyEvaluationStatus.APPROVAL_REQUIRED

        # Risk analyst denied ATLAS business report (even if proposal fabricated)
        risk = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        bad_risk_prop = ActionProposal.model_construct(
            **{
                **_proposal(identity=admin, action_type=ActionType.GENERATE_BUSINESS_REPORT,
                            risk_tier=RiskTier.TIER_1_LOW, source_agent=AgentName.ATLAS,
                            resource_type=ResourceType.BUSINESS_REPORT, ttl_hours=24).model_dump(),
                "requester_user_id": risk.user_id,
                "requester_role": risk.role,
                "permitted_scope": risk.authorized_scope,
            }
        )
        res_risk = self.evaluator.evaluate(
            PolicyEvaluationRequest.model_construct(
                proposal=bad_risk_prop,
                identity=risk,
                evaluated_at=_NOW,
                proposed_approver_id=None,
                proposed_approver_role=None,
                seen_idempotency_keys=None,
            )
        )
        assert res_risk.status == PolicyEvaluationStatus.INVALID_PROPOSAL
        assert res_risk.policy_allowed is False

        # Business analyst denied SHERLOCK fraud case
        biz = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
        bad_biz_prop = ActionProposal.model_construct(
            **{
                **_proposal(identity=admin).model_dump(),
                "requester_user_id": biz.user_id,
                "requester_role": biz.role,
                "permitted_scope": biz.authorized_scope,
            }
        )
        res_biz = self.evaluator.evaluate(
            PolicyEvaluationRequest.model_construct(
                proposal=bad_biz_prop,
                identity=biz,
                evaluated_at=_NOW,
                proposed_approver_id=None,
                proposed_approver_role=None,
                seen_idempotency_keys=None,
            )
        )
        assert res_biz.policy_allowed is False

    def test_customer_and_unassigned_roles_denied(self) -> None:
        admin = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        base_prop = _proposal(identity=admin)
        for role in (DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED):
            ident = _identity(role=role, scope=DataScope.NONE)
            res = self.evaluator.evaluate(
                PolicyEvaluationRequest(proposal=base_prop, identity=ident, evaluated_at=_NOW)
            )
            assert res.status == PolicyEvaluationStatus.POLICY_DENIED
            assert res.policy_allowed is False
            assert res.rejection_reasons[0].code == "unauthorized_identity"

    def test_self_approval_and_unauthorized_approver_role_rejected(self) -> None:
        ident = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        prop = _proposal(identity=ident)

        # Self-approval prohibited
        res_self = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=prop,
                identity=ident,
                proposed_approver_id=ident.user_id,
                evaluated_at=_NOW,
            )
        )
        assert res_self.status == PolicyEvaluationStatus.POLICY_DENIED
        assert res_self.rejection_reasons[0].code == "self_approval_prohibited"

        # Unauthorized approver role (business_analyst cannot approve CREATE_FRAUD_CASE)
        res_bad_approver = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=prop,
                identity=ident,
                proposed_approver_id=uuid4(),
                proposed_approver_role=DashboardRole.BUSINESS_ANALYST,
                evaluated_at=_NOW,
            )
        )
        assert res_bad_approver.status == PolicyEvaluationStatus.POLICY_DENIED
        assert res_bad_approver.rejection_reasons[0].code == "unauthorized_approver_role"

    def test_tier3_restricted_and_unsupported_actions_rejected(self) -> None:
        admin = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        valid_prop = _proposal(identity=admin)

        for cat in RestrictedActionCategory:
            tampered = ActionProposal.model_construct(
                **{**valid_prop.model_dump(), "action_type": cat.value}
            )
            res = self.evaluator.evaluate(
                PolicyEvaluationRequest.model_construct(
                    proposal=tampered,
                    identity=admin,
                    evaluated_at=_NOW,
                    proposed_approver_id=None,
                    proposed_approver_role=None,
                    seen_idempotency_keys=None,
                )
            )
            assert res.status == PolicyEvaluationStatus.POLICY_DENIED
            assert res.policy_allowed is False

        tampered_unknown = ActionProposal.model_construct(
            **{**valid_prop.model_dump(), "action_type": "delete_everything"}
        )
        res_unk = self.evaluator.evaluate(
            PolicyEvaluationRequest.model_construct(
                proposal=tampered_unknown,
                identity=admin,
                evaluated_at=_NOW,
                proposed_approver_id=None,
                proposed_approver_role=None,
                seen_idempotency_keys=None,
            )
        )
        assert res_unk.status == PolicyEvaluationStatus.INVALID_PROPOSAL

    def test_tampered_risk_tier_hash_scope_requester_expired_and_mock_provenance(self) -> None:
        ident = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        prop = _proposal(identity=ident)

        # Catalog risk-tier tampering
        tampered_tier = ActionProposal.model_construct(
            **{**prop.model_dump(), "risk_tier": RiskTier.TIER_1_LOW}
        )
        res_tier = self.evaluator.evaluate(
            PolicyEvaluationRequest.model_construct(
                proposal=tampered_tier,
                identity=ident,
                evaluated_at=_NOW,
                proposed_approver_id=None,
                proposed_approver_role=None,
                seen_idempotency_keys=None,
            )
        )
        assert res_tier.status == PolicyEvaluationStatus.INVALID_PROPOSAL

        # Payload hash tampering
        tampered_hash = ActionProposal.model_construct(
            **{**prop.model_dump(), "payload_hash": "0" * 64}
        )
        res_hash = self.evaluator.evaluate(
            PolicyEvaluationRequest.model_construct(
                proposal=tampered_hash,
                identity=ident,
                evaluated_at=_NOW,
                proposed_approver_id=None,
                proposed_approver_role=None,
                seen_idempotency_keys=None,
            )
        )
        assert res_hash.status == PolicyEvaluationStatus.INVALID_PROPOSAL

        # Proposal requester identity mismatch
        other_user = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        res_req = self.evaluator.evaluate(
            PolicyEvaluationRequest(proposal=prop, identity=other_user, evaluated_at=_NOW)
        )
        assert res_req.status == PolicyEvaluationStatus.POLICY_DENIED
        assert res_req.rejection_reasons[0].code == "requester_identity_mismatch"

        # Scope escalation attempt (risk_analyst claiming admin_scope)
        escalated_ident = _identity(DashboardRole.RISK_ANALYST, DataScope.ADMIN_SCOPE)
        res_scope = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=prop, identity=escalated_ident, evaluated_at=_NOW
            )
        )
        assert res_scope.status == PolicyEvaluationStatus.POLICY_DENIED

        # Expired proposal rejected
        res_exp = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=prop,
                identity=ident,
                evaluated_at=prop.expires_at + timedelta(seconds=1),
            )
        )
        assert res_exp.status == PolicyEvaluationStatus.INVALID_PROPOSAL
        assert res_exp.rejection_reasons[0].code == "proposal_expired"

        # Mock provenance manipulation rejected
        non_mock = ActionProposal.model_construct(**{**prop.model_dump(), "is_mock": False})
        res_mock = self.evaluator.evaluate(
            PolicyEvaluationRequest.model_construct(
                proposal=non_mock,
                identity=ident,
                evaluated_at=_NOW,
                proposed_approver_id=None,
                proposed_approver_role=None,
                seen_idempotency_keys=None,
            )
        )
        assert res_mock.status == PolicyEvaluationStatus.INVALID_PROPOSAL

        # Conflicting idempotency key rejected
        res_conflict = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=prop,
                identity=ident,
                seen_idempotency_keys={prop.idempotency_key: (uuid4(), prop.payload_hash)},
                evaluated_at=_NOW,
            )
        )
        assert res_conflict.status == PolicyEvaluationStatus.INVALID_PROPOSAL
        assert res_conflict.rejection_reasons[0].code == "conflicting_idempotency_key"

    def test_deterministic_repeatability_and_permission_engine_audit(self) -> None:
        ident = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        prop = _proposal(identity=ident)
        req = PolicyEvaluationRequest(proposal=prop, identity=ident, evaluated_at=_NOW)
        r1 = self.evaluator.evaluate(req)
        r2 = self.evaluator.evaluate(req)
        assert r1 == r2

    @pytest.mark.asyncio
    async def test_evaluate_with_permission_engine_audits_agent(self) -> None:
        audit_repo = InMemoryAuditRepository()
        perm_engine = PermissionEngine(audit_service=AuditService(repository=audit_repo))
        evaluator = DeterministicRiskPolicyEvaluator(permission_engine=perm_engine)
        ident = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        prop = _proposal(identity=ident)
        res = await evaluator.evaluate_with_permission_engine(
            PolicyEvaluationRequest(proposal=prop, identity=ident, evaluated_at=_NOW)
        )
        assert res.status == PolicyEvaluationStatus.APPROVAL_REQUIRED
        events = await audit_repo.query_events()
        assert len(events) == 1
        assert events[0].access_decision == "ALLOW"


class TestStep4RemediationHardening:
    def setup_method(self) -> None:
        self.evaluator = DeterministicRiskPolicyEvaluator()

    @pytest.mark.parametrize(
        ("action_type", "risk_tier", "source_agent", "resource_type", "res_id", "bad_params"),
        [
            (
                ActionType.CREATE_FRAUD_CASE,
                RiskTier.TIER_2_SENSITIVE,
                AgentName.SHERLOCK,
                ResourceType.FRAUD_CASE,
                "case-1",
                {
                    "case_title": "Fraud case",
                    "severity": "high",
                    "suspect_transaction_ids": ["txn-1"],
                    "unexpected_extra": True,
                },
            ),
            (
                ActionType.CREATE_FRAUD_CASE,
                RiskTier.TIER_2_SENSITIVE,
                AgentName.SHERLOCK,
                ResourceType.FRAUD_CASE,
                "case-1",
                {"case_title": "Missing required fields"},
            ),
            (
                ActionType.CREATE_FRAUD_CASE,
                RiskTier.TIER_2_SENSITIVE,
                AgentName.SHERLOCK,
                ResourceType.FRAUD_CASE,
                "case-1",
                {
                    "case_title": "Fraud case",
                    "severity": "high",
                    "suspect_transaction_ids": 12345,
                },
            ),
            (
                ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                RiskTier.TIER_2_SENSITIVE,
                AgentName.SHERLOCK,
                ResourceType.TRANSACTION,
                "txn-1",
                {
                    "transaction_id": "txn-other",
                    "reason_code": "velocity_spike",
                    "severity": "high",
                },
            ),
            (
                ActionType.ESCALATE_ACCOUNT_REVIEW,
                RiskTier.TIER_2_SENSITIVE,
                AgentName.SHERLOCK,
                ResourceType.ACCOUNT,
                "acc-1",
                {
                    "account_id": "acc-other",
                    "escalation_reason": "High risk score.",
                    "priority": "urgent",
                },
            ),
        ],
    )
    def test_med01_rejects_invalid_parameters_and_resource_mismatches(
        self,
        action_type: ActionType,
        risk_tier: RiskTier,
        source_agent: AgentName,
        resource_type: ResourceType,
        res_id: str,
        bad_params: dict[str, Any],
    ) -> None:
        ident = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        prop = _proposal(
            identity=ident,
            action_type=action_type,
            risk_tier=risk_tier,
            source_agent=source_agent,
            resource_type=resource_type,
            resource_id=res_id,
            params=bad_params,
            ttl_hours=4 if action_type == ActionType.ESCALATE_ACCOUNT_REVIEW else 12,
        )
        res = self.evaluator.evaluate(
            PolicyEvaluationRequest(proposal=prop, identity=ident, evaluated_at=_NOW)
        )
        assert res.status == PolicyEvaluationStatus.INVALID_PROPOSAL
        assert res.policy_allowed is False

    def test_med02_scope_isolated_approver_roles_on_financial_report_and_admin_scope(
        self,
    ) -> None:
        fin_params = {
            "report_scope": "portfolio",
            "period_label": "2026-Q4",
            "include_sections": ["cash_flow"],
        }

        # risk_scope proposal: business_analyst approver DENIED; admin & risk_analyst ALLOWED
        risk_ident = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        risk_prop = _proposal(
            identity=risk_ident,
            action_type=ActionType.GENERATE_FINANCIAL_REPORT,
            risk_tier=RiskTier.TIER_1_LOW,
            source_agent=AgentName.FINN,
            resource_type=ResourceType.FINANCIAL_REPORT,
            resource_id="fin-risk-1",
            params=fin_params,
            ttl_hours=24,
        )
        res_cross = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=risk_prop,
                identity=risk_ident,
                proposed_approver_id=uuid4(),
                proposed_approver_role=DashboardRole.BUSINESS_ANALYST,
                evaluated_at=_NOW,
            )
        )
        assert res_cross.status == PolicyEvaluationStatus.POLICY_DENIED
        assert res_cross.rejection_reasons[0].code == "unauthorized_approver_role"

        res_same = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=risk_prop,
                identity=risk_ident,
                proposed_approver_id=uuid4(),
                proposed_approver_role=DashboardRole.RISK_ANALYST,
                evaluated_at=_NOW,
            )
        )
        assert res_same.status == PolicyEvaluationStatus.APPROVAL_REQUIRED
        assert res_same.eligible_approver_roles == frozenset(
            {DashboardRole.ADMIN, DashboardRole.RISK_ANALYST}
        )

        # business_scope proposal: risk_analyst approver must be DENIED
        biz_ident = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
        biz_prop = _proposal(
            identity=biz_ident,
            action_type=ActionType.GENERATE_FINANCIAL_REPORT,
            risk_tier=RiskTier.TIER_1_LOW,
            source_agent=AgentName.FINN,
            resource_type=ResourceType.FINANCIAL_REPORT,
            resource_id="fin-biz-1",
            params=fin_params,
            ttl_hours=24,
        )
        res_biz_cross = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=biz_prop,
                identity=biz_ident,
                proposed_approver_id=uuid4(),
                proposed_approver_role=DashboardRole.RISK_ANALYST,
                evaluated_at=_NOW,
            )
        )
        assert res_biz_cross.status == PolicyEvaluationStatus.POLICY_DENIED

        # admin_scope proposal: specialist roles cannot approve admin_scope; peer admin ALLOWED
        admin_ident = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        admin_prop = _proposal(
            identity=admin_ident,
            action_type=ActionType.GENERATE_FINANCIAL_REPORT,
            risk_tier=RiskTier.TIER_1_LOW,
            source_agent=AgentName.FINN,
            resource_type=ResourceType.FINANCIAL_REPORT,
            resource_id="fin-adm-1",
            params=fin_params,
            ttl_hours=24,
        )
        res_adm_spec = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=admin_prop,
                identity=admin_ident,
                proposed_approver_id=uuid4(),
                proposed_approver_role=DashboardRole.RISK_ANALYST,
                evaluated_at=_NOW,
            )
        )
        assert res_adm_spec.status == PolicyEvaluationStatus.POLICY_DENIED

        res_adm_peer = self.evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=admin_prop,
                identity=admin_ident,
                proposed_approver_id=uuid4(),
                proposed_approver_role=DashboardRole.ADMIN,
                evaluated_at=_NOW,
            )
        )
        assert res_adm_peer.status == PolicyEvaluationStatus.APPROVAL_REQUIRED
        assert res_adm_peer.eligible_approver_roles == frozenset({DashboardRole.ADMIN})

    @pytest.mark.asyncio
    async def test_low01_permission_engine_denial_and_unexpected_error(self) -> None:
        class _DenyingPermissionEngine:
            async def authorize_agent(self, **kwargs: Any) -> Any:
                raise AuthorizationError("secret-token-should-not-leak")

        class _BrokenPermissionEngine:
            async def authorize_agent(self, **kwargs: Any) -> Any:
                raise RuntimeError("unexpected programming bug")

        ident = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        prop = _proposal(identity=ident)

        deny_eval = DeterministicRiskPolicyEvaluator(
            permission_engine=_DenyingPermissionEngine()  # type: ignore[arg-type]
        )
        res = await deny_eval.evaluate_with_permission_engine(
            PolicyEvaluationRequest(proposal=prop, identity=ident, evaluated_at=_NOW)
        )
        assert res.status == PolicyEvaluationStatus.POLICY_DENIED
        assert res.rejection_reasons[0].code == "permission_engine_denied"
        assert "secret-token" not in res.rejection_reasons[0].message

        broken_eval = DeterministicRiskPolicyEvaluator(
            permission_engine=_BrokenPermissionEngine()  # type: ignore[arg-type]
        )
        with pytest.raises(RuntimeError, match="unexpected programming bug"):
            await broken_eval.evaluate_with_permission_engine(
                PolicyEvaluationRequest(proposal=prop, identity=ident, evaluated_at=_NOW)
            )
