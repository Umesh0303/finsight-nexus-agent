"""Tests for Phase 8 Step 3: Deterministic Action Planner."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from src.agents.nexus.action_planner import (
    ActionPlanningError,
    ActionPlanRequest,
    DeterministicActionPlanner,
)
from src.agents.nexus.decision_engine import (
    ConfidenceAssessment,
    DecisionEvidence,
    DecisionReason,
    DecisionResult,
    DecisionStatus,
)
from src.approvals.catalog import ActionType, ResourceType, RiskTier
from src.approvals.schemas import compute_canonical_payload_hash
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.schemas.tasks import AgentName

_NOW = datetime(2026, 12, 13, 14, 0, 0, tzinfo=UTC)


def _identity(
    role: DashboardRole = DashboardRole.RISK_ANALYST,
    scope: DataScope = DataScope.RISK_SCOPE,
    account_status: str = "active",
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-step3-001",
        authorized_scope=scope,
    )


def _justified_decision(
    *,
    action_type: ActionType = ActionType.CREATE_FRAUD_CASE,
    source_agents: list[AgentName] | None = None,
    status: DecisionStatus = DecisionStatus.ACTION_JUSTIFIED,
    is_mock: bool = True,
) -> DecisionResult:
    return DecisionResult(
        decision_id=uuid4(),
        task_id=uuid4(),
        correlation_id="corr-step3-01",
        status=status,
        selected_action_type=action_type if status == DecisionStatus.ACTION_JUSTIFIED else None,
        supporting_findings=[
            {"source_agent": AgentName.SHERLOCK.value, "finding": "Correlated anomaly."}
        ],
        evidence_references=[
            DecisionEvidence(
                reference="txn-ev-901",
                source_agent=(source_agents[0] if source_agents else AgentName.SHERLOCK),
                finding_summary="Correlated anomaly.",
            )
        ],
        confidence_assessment=ConfidenceAssessment(
            overall_confidence=0.90,
            threshold_applied=0.65,
            meets_threshold=True,
            evidence_count=1,
            finding_count=1,
            conflict_count=0,
        ),
        reasons=[
            DecisionReason(
                code="action_justified_by_validated_evidence",
                rule_name="deterministic_decision_rule",
                message="Validated evidence supports action.",
            )
        ],
        limitations=["Underlying analysis includes synthetic/mock data (is_mock=True)."],
        evaluated_at=_NOW,
        source_agents=source_agents if source_agents is not None else [AgentName.SHERLOCK],
        is_mock=is_mock,
    )


class TestDeterministicActionPlanner:
    def setup_method(self) -> None:
        self.planner = DeterministicActionPlanner()

    @pytest.mark.parametrize(
        (
            "action_type",
            "role",
            "scope",
            "source_agents",
            "resource_id",
            "params",
            "expected_tier",
            "expected_res_type",
            "expected_ttl_hours",
        ),
        [
            (
                ActionType.GENERATE_FINANCIAL_REPORT,
                DashboardRole.BUSINESS_ANALYST,
                DataScope.BUSINESS_SCOPE,
                [AgentName.FINN],
                "fin-rep-001",
                {
                    "report_scope": "portfolio",
                    "period_label": "2026-Q4",
                    "include_sections": ["cash_flow", "spending"],
                },
                RiskTier.TIER_1_LOW,
                ResourceType.FINANCIAL_REPORT,
                24,
            ),
            (
                ActionType.GENERATE_BUSINESS_REPORT,
                DashboardRole.BUSINESS_ANALYST,
                DataScope.BUSINESS_SCOPE,
                [AgentName.ATLAS],
                "biz-rep-001",
                {
                    "report_scope": "merchant",
                    "period_label": "2026-12",
                    "include_sections": ["revenue", "segments"],
                },
                RiskTier.TIER_1_LOW,
                ResourceType.BUSINESS_REPORT,
                24,
            ),
            (
                ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
                [AgentName.SHERLOCK],
                "txn-555",
                {
                    "transaction_id": "txn-555",
                    "reason_code": "velocity_spike",
                    "severity": "high",
                },
                RiskTier.TIER_2_SENSITIVE,
                ResourceType.TRANSACTION,
                12,
            ),
            (
                ActionType.CREATE_FRAUD_CASE,
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
                [AgentName.SHERLOCK],
                "case-777",
                {
                    "case_title": "Velocity anomaly cluster",
                    "severity": "high",
                    "suspect_transaction_ids": ["txn-555", "txn-556"],
                },
                RiskTier.TIER_2_SENSITIVE,
                ResourceType.FRAUD_CASE,
                12,
            ),
            (
                ActionType.ESCALATE_ACCOUNT_REVIEW,
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
                [AgentName.SHERLOCK],
                "acc-888",
                {
                    "account_id": "acc-888",
                    "escalation_reason": "Sustained multi-indicator risk score above 80.",
                    "priority": "urgent",
                },
                RiskTier.TIER_2_SENSITIVE,
                ResourceType.ACCOUNT,
                4,
            ),
        ],
    )
    def test_valid_proposal_for_all_five_catalog_actions(
        self,
        action_type: ActionType,
        role: DashboardRole,
        scope: DataScope,
        source_agents: list[AgentName],
        resource_id: str,
        params: dict[str, Any],
        expected_tier: RiskTier,
        expected_res_type: ResourceType,
        expected_ttl_hours: int,
    ) -> None:
        decision = _justified_decision(action_type=action_type, source_agents=source_agents)
        identity = _identity(role=role, scope=scope)
        req = ActionPlanRequest(
            decision_result=decision,
            identity=identity,
            target_resource_id=resource_id,
            proposed_parameters=params,
            planned_at=_NOW,
        )
        proposal = self.planner.plan(req)
        assert proposal.action_type == action_type
        assert proposal.risk_tier == expected_tier
        assert proposal.target_resource_type == expected_res_type
        assert proposal.target_resource_id == resource_id
        assert proposal.permitted_scope == scope
        assert proposal.requester_role == role
        assert proposal.requester_user_id == identity.user_id
        assert proposal.expires_at == _NOW + timedelta(hours=expected_ttl_hours)
        assert proposal.is_mock is True
        assert proposal.idempotency_key.startswith(
            f"p8:{identity.user_id.hex[:8]}:{action_type.value}:"
        )
        expected_hash = compute_canonical_payload_hash(
            action_type=action_type,
            target_resource_type=expected_res_type.value,
            target_resource_id=resource_id,
            permitted_scope=scope,
            payload=params,
        )
        assert proposal.payload_hash == expected_hash

    @pytest.mark.parametrize(
        "status",
        [
            DecisionStatus.NO_ACTION_REQUIRED,
            DecisionStatus.INSUFFICIENT_EVIDENCE,
            DecisionStatus.CONFLICTING_EVIDENCE,
            DecisionStatus.ACTION_NOT_PERMITTED,
        ],
    )
    def test_non_justified_decision_rejected(self, status: DecisionStatus) -> None:
        decision = _justified_decision(status=status)
        req = ActionPlanRequest(
            decision_result=decision,
            identity=_identity(),
            target_resource_id="case-1",
            proposed_parameters={
                "case_title": "Test case",
                "severity": "high",
                "suspect_transaction_ids": ["txn-1"],
            },
            planned_at=_NOW,
        )
        with pytest.raises(ActionPlanningError) as exc_info:
            self.planner.plan(req)
        assert exc_info.value.reason_code == "decision_not_justified"

    def test_role_scope_customer_unassigned_and_source_agent_denials(self) -> None:
        decision = _justified_decision(action_type=ActionType.CREATE_FRAUD_CASE)
        valid_params = {
            "case_title": "Fraud case title",
            "severity": "high",
            "suspect_transaction_ids": ["txn-1"],
        }

        # Customer denied
        with pytest.raises(ActionPlanningError) as exc_cust:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=decision,
                    identity=_identity(DashboardRole.CUSTOMER, DataScope.NONE),
                    target_resource_id="case-1",
                    proposed_parameters=valid_params,
                    planned_at=_NOW,
                )
            )
        assert exc_cust.value.reason_code == "unauthorized_identity"

        # Unassigned denied
        with pytest.raises(ActionPlanningError):
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=decision,
                    identity=_identity(DashboardRole.UNASSIGNED, DataScope.NONE),
                    target_resource_id="case-1",
                    proposed_parameters=valid_params,
                    planned_at=_NOW,
                )
            )

        # Business analyst denied on CREATE_FRAUD_CASE
        with pytest.raises(ActionPlanningError) as exc_role:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=decision,
                    identity=_identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE),
                    target_resource_id="case-1",
                    proposed_parameters=valid_params,
                    planned_at=_NOW,
                )
            )
        assert exc_role.value.reason_code == "role_not_permitted"

        # Role/scope mismatch (admin with risk_scope)
        with pytest.raises(ActionPlanningError) as exc_scope:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=decision,
                    identity=_identity(DashboardRole.ADMIN, DataScope.RISK_SCOPE),
                    target_resource_id="case-1",
                    proposed_parameters=valid_params,
                    planned_at=_NOW,
                )
            )
        assert exc_scope.value.reason_code == "scope_not_permitted"

        # Invalid source agent (ATLAS cannot originate CREATE_FRAUD_CASE)
        bad_src_decision = _justified_decision(
            action_type=ActionType.CREATE_FRAUD_CASE,
            source_agents=[AgentName.ATLAS],
        )
        with pytest.raises(ActionPlanningError) as exc_src:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=bad_src_decision,
                    identity=_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
                    target_resource_id="case-1",
                    proposed_parameters=valid_params,
                    planned_at=_NOW,
                )
            )
        assert exc_src.value.reason_code == "invalid_source_agent_provenance"

    def test_missing_and_unexpected_parameters_and_invalid_resource_id(self) -> None:
        decision = _justified_decision(action_type=ActionType.CREATE_FRAUD_CASE)

        # Invalid target_resource_id (path traversal / spaces)
        with pytest.raises(ValidationError):
            ActionPlanRequest(
                decision_result=decision,
                identity=_identity(),
                target_resource_id="../etc/passwd",
                proposed_parameters={},
                planned_at=_NOW,
            )

        # Missing required parameter
        with pytest.raises(ActionPlanningError) as exc_missing:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=decision,
                    identity=_identity(),
                    target_resource_id="case-1",
                    proposed_parameters={"case_title": "Missing fields"},
                    planned_at=_NOW,
                )
            )
        assert exc_missing.value.reason_code == "invalid_action_parameters"

        # Unexpected extra parameter (extra="forbid")
        with pytest.raises(ActionPlanningError) as exc_extra:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=decision,
                    identity=_identity(),
                    target_resource_id="case-1",
                    proposed_parameters={
                        "case_title": "Fraud case title",
                        "severity": "high",
                        "suspect_transaction_ids": ["txn-1"],
                        "freeze_account": True,
                    },
                    planned_at=_NOW,
                )
            )
        assert exc_extra.value.reason_code == "invalid_action_parameters"

    def test_non_mock_rejected_deterministic_repeatability_and_deduplication(self) -> None:
        non_mock = _justified_decision(is_mock=False)
        valid_params = {
            "case_title": "Fraud case title",
            "severity": "high",
            "suspect_transaction_ids": ["txn-1"],
        }
        with pytest.raises(ActionPlanningError) as exc_mock:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=non_mock,
                    identity=_identity(),
                    target_resource_id="case-1",
                    proposed_parameters=valid_params,
                    planned_at=_NOW,
                )
            )
        assert exc_mock.value.reason_code == "non_mock_decision_not_supported"

        decision = _justified_decision()
        req = ActionPlanRequest(
            decision_result=decision,
            identity=_identity(),
            target_resource_id="case-1",
            proposed_parameters=valid_params,
            planned_at=_NOW,
        )
        p1 = self.planner.plan(req)
        p2 = self.planner.plan(req)
        assert p1 == p2
        assert len(self.planner.deduplicate_proposals([p1, p2])) == 1

    def test_malformed_decision_result_and_missing_evidence(self) -> None:
        # Malformed DecisionResult bypassed via model_construct
        malformed = DecisionResult.model_construct(
            decision_id=uuid4(),
            task_id=uuid4(),
            correlation_id="corr-bad",
            status=DecisionStatus.ACTION_JUSTIFIED,
            selected_action_type=ActionType.CREATE_FRAUD_CASE,
            supporting_findings=[],
            evidence_references=[],
            confidence_assessment=ConfidenceAssessment(
                overall_confidence=0.9,
                threshold_applied=0.65,
                meets_threshold=True,
                evidence_count=0,
                finding_count=0,
                conflict_count=0,
            ),
            rejected_alternatives=[],
            reasons=[
                DecisionReason(
                    code="ok",
                    rule_name="test",
                    message="Constructed without validation.",
                )
            ],
            limitations=[],
            evaluated_at=_NOW,
            source_agents=[AgentName.SHERLOCK],
            is_mock=True,
        )
        with pytest.raises(ValidationError):
            ActionPlanRequest(
                decision_result=malformed,
                identity=_identity(),
                target_resource_id="case-1",
                proposed_parameters={
                    "case_title": "Fraud case title",
                    "severity": "high",
                    "suspect_transaction_ids": ["txn-1"],
                },
                planned_at=_NOW,
            )

        bypassed_req = ActionPlanRequest.model_construct(
            decision_result=malformed,
            identity=_identity(),
            target_resource_id="case-1",
            proposed_parameters={
                "case_title": "Fraud case title",
                "severity": "high",
                "suspect_transaction_ids": ["txn-1"],
            },
            planned_at=_NOW,
            action_id=None,
        )
        with pytest.raises(ActionPlanningError) as exc_mal:
            self.planner.plan(bypassed_req)
        assert exc_mal.value.reason_code == "malformed_decision_result"


class TestStep3RemediationHardening:
    def setup_method(self) -> None:
        self.planner = DeterministicActionPlanner()

    def test_high01_idempotency_user_isolation_and_conflict_detection(self) -> None:
        decision = _justified_decision(action_type=ActionType.CREATE_FRAUD_CASE)
        params = {
            "case_title": "Velocity cluster",
            "severity": "high",
            "suspect_transaction_ids": ["txn-1"],
        }
        user_a = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        user_b = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)

        # Same user + same payload -> deterministic identical proposal & key
        req_a1 = ActionPlanRequest(
            decision_result=decision,
            identity=user_a,
            target_resource_id="case-1",
            proposed_parameters=params,
            planned_at=_NOW,
        )
        p_a1 = self.planner.plan(req_a1)
        p_a2 = self.planner.plan(req_a1)
        assert p_a1.idempotency_key == p_a2.idempotency_key
        assert len(self.planner.deduplicate_proposals([p_a1, p_a2])) == 1

        # Different users + same payload -> distinct keys & kept separate
        p_b = self.planner.plan(
            ActionPlanRequest(
                decision_result=decision,
                identity=user_b,
                target_resource_id="case-1",
                proposed_parameters=params,
                planned_at=_NOW,
            )
        )
        assert p_b.idempotency_key != p_a1.idempotency_key
        assert len(self.planner.deduplicate_proposals([p_a1, p_b])) == 2

        # Same user + different payload -> distinct keys & kept separate
        p_a_diff_payload = self.planner.plan(
            ActionPlanRequest(
                decision_result=decision,
                identity=user_a,
                target_resource_id="case-1",
                proposed_parameters={**params, "severity": "critical"},
                planned_at=_NOW,
            )
        )
        assert p_a_diff_payload.idempotency_key != p_a1.idempotency_key
        assert len(self.planner.deduplicate_proposals([p_a1, p_a_diff_payload])) == 2

        # Same user + different target_resource_id -> distinct keys & kept separate
        p_a_diff_res = self.planner.plan(
            ActionPlanRequest(
                decision_result=decision,
                identity=user_a,
                target_resource_id="case-2",
                proposed_parameters=params,
                planned_at=_NOW,
            )
        )
        assert p_a_diff_res.idempotency_key != p_a1.idempotency_key

        # Same idempotency_key with conflicting payload/user/resource -> fail closed
        conflicting = p_a1.model_copy(
            update={"requester_user_id": user_b.user_id}
        )
        with pytest.raises(ActionPlanningError) as exc_conflict:
            self.planner.deduplicate_proposals([p_a1, conflicting])
        assert exc_conflict.value.reason_code == "idempotency_conflict"

    def test_med01_target_resource_mismatch_and_missing_identifiers(self) -> None:
        # Transaction target mismatch
        flag_decision = _justified_decision(action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW)
        with pytest.raises(ActionPlanningError) as exc_txn:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=flag_decision,
                    identity=_identity(),
                    target_resource_id="txn-approved-1",
                    proposed_parameters={
                        "transaction_id": "txn-substituted-2",
                        "reason_code": "velocity_spike",
                        "severity": "high",
                    },
                    planned_at=_NOW,
                )
            )
        assert exc_txn.value.reason_code == "target_resource_mismatch"

        # Missing transaction_id
        with pytest.raises(ActionPlanningError) as exc_txn_missing:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=flag_decision,
                    identity=_identity(),
                    target_resource_id="txn-approved-1",
                    proposed_parameters={"reason_code": "velocity_spike", "severity": "high"},
                    planned_at=_NOW,
                )
            )
        assert exc_txn_missing.value.reason_code == "invalid_action_parameters"

        # Account target mismatch
        esc_decision = _justified_decision(action_type=ActionType.ESCALATE_ACCOUNT_REVIEW)
        with pytest.raises(ActionPlanningError) as exc_acc:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=esc_decision,
                    identity=_identity(),
                    target_resource_id="acc-approved-1",
                    proposed_parameters={
                        "account_id": "acc-substituted-2",
                        "escalation_reason": "Risk score exceeded 80.",
                        "priority": "urgent",
                    },
                    planned_at=_NOW,
                )
            )
        assert exc_acc.value.reason_code == "target_resource_mismatch"

        # Missing account_id
        with pytest.raises(ActionPlanningError) as exc_acc_missing:
            self.planner.plan(
                ActionPlanRequest(
                    decision_result=esc_decision,
                    identity=_identity(),
                    target_resource_id="acc-approved-1",
                    proposed_parameters={
                        "escalation_reason": "Risk score exceeded 80.",
                        "priority": "urgent",
                    },
                    planned_at=_NOW,
                )
            )
        assert exc_acc_missing.value.reason_code == "invalid_action_parameters"

    @pytest.mark.parametrize(
        ("message", "expected_code"),
        [
            ("abc", "invalid_business_justification"),
            ("abcd", "invalid_business_justification"),
            ("", "invalid_business_justification"),
            ("     ", "invalid_business_justification"),
            ("x" * 1001, None),
        ],
    )
    def test_low01_business_justification_boundaries(
        self, message: str, expected_code: str | None
    ) -> None:
        base = _justified_decision(action_type=ActionType.CREATE_FRAUD_CASE)
        if message in {"", "     "}:
            # Bypass DecisionReason validation via model_construct to test planner defense
            bad_reason = DecisionReason.model_construct(
                code="ok", rule_name="test", message=message
            )
            decision = base.model_copy(update={"reasons": [bad_reason]})
            req = ActionPlanRequest.model_construct(
                decision_result=decision,
                identity=_identity(),
                target_resource_id="case-1",
                proposed_parameters={
                    "case_title": "Fraud case title",
                    "severity": "high",
                    "suspect_transaction_ids": ["txn-1"],
                },
                planned_at=_NOW,
                action_id=None,
            )
        else:
            # 3-char, 4-char, or 1001-char (>1000 via model_construct / combined reasons)
            if len(message) > 1000:
                r1 = DecisionReason(code="r1", rule_name="test", message="a" * 1000)
                r2 = DecisionReason(code="r2", rule_name="test", message="b" * 1000)
                r3 = DecisionReason(code="r3", rule_name="test", message="c" * 10)
                decision = base.model_copy(update={"reasons": [r1, r2, r3]})
                expected_code = "justification_too_long"
            else:
                r = DecisionReason(code="r1", rule_name="test", message=message)
                decision = base.model_copy(update={"reasons": [r]})
            req = ActionPlanRequest(
                decision_result=decision,
                identity=_identity(),
                target_resource_id="case-1",
                proposed_parameters={
                    "case_title": "Fraud case title",
                    "severity": "high",
                    "suspect_transaction_ids": ["txn-1"],
                },
                planned_at=_NOW,
            )

        with pytest.raises(ActionPlanningError) as exc:
            self.planner.plan(req)
        assert exc.value.reason_code == expected_code

    def test_low01_exact_max_length_2000_succeeds(self) -> None:
        base = _justified_decision(action_type=ActionType.CREATE_FRAUD_CASE)
        r1 = DecisionReason(code="r1", rule_name="test", message="a" * 1000)
        r2 = DecisionReason(code="r2", rule_name="test", message="b" * 998)
        # "a"*1000 + "; " + "b"*998 == 2000 chars
        decision = base.model_copy(update={"reasons": [r1, r2]})
        proposal = self.planner.plan(
            ActionPlanRequest(
                decision_result=decision,
                identity=_identity(),
                target_resource_id="case-1",
                proposed_parameters={
                    "case_title": "Fraud case title",
                    "severity": "high",
                    "suspect_transaction_ids": ["txn-1"],
                },
                planned_at=_NOW,
            )
        )
        assert len(proposal.business_justification) == 2000
