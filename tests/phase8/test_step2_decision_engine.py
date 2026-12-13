"""Tests for Phase 8 Step 2: Deterministic Decision Engine."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from src.agents.nexus.decision_engine import (
    ConfidenceAssessment,
    DecisionReason,
    DecisionRequest,
    DecisionResult,
    DecisionStatus,
    DeterministicDecisionEngine,
)
from src.agents.nexus.schemas import (
    AggregatedTaskResult,
    ConflictItem,
    ExecutionStrategy,
    IntentCategory,
)
from src.approvals.catalog import ActionType, RestrictedActionCategory
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.schemas.tasks import AgentName

_NOW = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)


def _identity(
    role: DashboardRole = DashboardRole.RISK_ANALYST,
    scope: DataScope = DataScope.RISK_SCOPE,
    account_status: str = "active",
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-step2-001",
        authorized_scope=scope,
    )


def _aggregated(
    task_id: UUID,
    *,
    intent: IntentCategory = IntentCategory.FRAUD_INVESTIGATION,
    successful_agents: list[AgentName] | None = None,
    findings: list[dict[str, Any]] | None = None,
    evidence_references: list[dict[str, Any]] | None = None,
    recommendations: list[dict[str, Any]] | None = None,
    metrics: dict[str, Any] | None = None,
    conflicts: list[ConflictItem] | None = None,
    unresolved_conflicts: list[ConflictItem] | None = None,
    data_sources: dict[str, str] | None = None,
    validation_issues: list[dict[str, Any]] | None = None,
    overall_confidence: float = 0.85,
    limitations: list[str] | None = None,
    contains_mock_data: bool = True,
) -> AggregatedTaskResult:
    agents = successful_agents if successful_agents is not None else [AgentName.SHERLOCK]
    return AggregatedTaskResult(
        task_id=task_id,
        intent=intent,
        selected_agents=agents,
        successful_agents=agents,
        failed_agents=[],
        execution_strategy=ExecutionStrategy.SINGLE,
        findings=(
            findings
            if findings is not None
            else [
                {
                    "source_agent": AgentName.SHERLOCK.value,
                    "finding": "Unusual velocity spike detected across 5 transactions.",
                }
            ]
        ),
        evidence_references=(
            evidence_references
            if evidence_references is not None
            else [
                {
                    "source_agent": AgentName.SHERLOCK.value,
                    "reference": "txn-ev-101",
                }
            ]
        ),
        recommendations=recommendations if recommendations is not None else [],
        metrics=(
            metrics
            if metrics is not None
            else {AgentName.SHERLOCK.value: {"risk_score": "74.50"}}
        ),
        conflicts=conflicts if conflicts is not None else [],
        unresolved_conflicts=unresolved_conflicts if unresolved_conflicts is not None else [],
        data_sources=(
            data_sources
            if data_sources is not None
            else {AgentName.SHERLOCK.value: "synthetic_fixture"}
        ),
        validation_issues=validation_issues if validation_issues is not None else [],
        overall_confidence=overall_confidence,
        limitations=limitations if limitations is not None else [],
        contains_mock_data=contains_mock_data,
    )


class TestDeterministicDecisionEngine:
    def setup_method(self) -> None:
        self.engine = DeterministicDecisionEngine()

    def test_valid_justified_action_and_mock_provenance(self) -> None:
        task_id = uuid4()
        req = DecisionRequest(
            task_id=task_id,
            correlation_id="corr-step2-01",
            identity=_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
            aggregated_result=_aggregated(task_id),
            evaluated_at=_NOW,
        )
        res = self.engine.evaluate(req)
        assert res.status == DecisionStatus.ACTION_JUSTIFIED
        assert res.selected_action_type == ActionType.CREATE_FRAUD_CASE
        assert res.is_mock is True
        assert any("synthetic/mock" in lim.lower() for lim in res.limitations)
        assert len(res.evidence_references) == 1
        assert res.confidence_assessment.meets_threshold is True
        # Lower-priority candidate should be recorded in rejected_alternatives
        assert any(
            alt.candidate_action == ActionType.FLAG_TRANSACTION_FOR_REVIEW.value
            for alt in res.rejected_alternatives
        )

    def test_no_action_required_for_informational_findings(self) -> None:
        task_id = uuid4()
        agg = _aggregated(
            task_id,
            intent=IntentCategory.FINANCIAL_INTELLIGENCE,
            successful_agents=[AgentName.FINN],
            findings=[
                {
                    "source_agent": AgentName.FINN.value,
                    "finding": "Normal activity with no anomalies observed.",
                }
            ],
            evidence_references=[
                {"source_agent": AgentName.FINN.value, "reference": "acct-ev-1"}
            ],
            metrics={},
            data_sources={AgentName.FINN.value: "synthetic_fixture"},
        )
        req = DecisionRequest(
            task_id=task_id,
            correlation_id="corr-info-01",
            identity=_identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE),
            aggregated_result=agg,
            evaluated_at=_NOW,
        )
        res = self.engine.evaluate(req)
        assert res.status == DecisionStatus.NO_ACTION_REQUIRED
        assert res.selected_action_type is None

    def test_insufficient_evidence_missing_findings_or_evidence_or_low_confidence(self) -> None:
        task_id = uuid4()
        # Missing evidence
        res_no_ev = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-insuf-1",
                identity=_identity(),
                aggregated_result=_aggregated(task_id, evidence_references=[]),
                evaluated_at=_NOW,
            )
        )
        assert res_no_ev.status == DecisionStatus.INSUFFICIENT_EVIDENCE
        assert res_no_ev.selected_action_type is None

        # Low confidence
        res_low_conf = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-insuf-2",
                identity=_identity(),
                aggregated_result=_aggregated(task_id, overall_confidence=0.40),
                evaluated_at=_NOW,
            )
        )
        assert res_low_conf.status == DecisionStatus.INSUFFICIENT_EVIDENCE
        assert res_low_conf.confidence_assessment.meets_threshold is False

        # No successful agents
        res_no_agents = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-insuf-3",
                identity=_identity(),
                aggregated_result=_aggregated(task_id, successful_agents=[]),
                evaluated_at=_NOW,
            )
        )
        assert res_no_agents.status == DecisionStatus.INSUFFICIENT_EVIDENCE

    def test_conflicting_findings_and_contradictory_limitations(self) -> None:
        task_id = uuid4()
        conflict = ConflictItem(
            agents=[AgentName.FINN, AgentName.SHERLOCK],
            description="Conflicting assessment.",
            severity="high",
        )
        res_conflict = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-conf-1",
                identity=_identity(),
                aggregated_result=_aggregated(
                    task_id,
                    conflicts=[conflict],
                    unresolved_conflicts=[conflict],
                ),
                evaluated_at=_NOW,
            )
        )
        assert res_conflict.status == DecisionStatus.CONFLICTING_EVIDENCE
        assert res_conflict.selected_action_type is None

        res_lim_conflict = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-conf-2",
                identity=_identity(),
                aggregated_result=_aggregated(
                    task_id,
                    limitations=["Contradictory merchant totals across periods."],
                ),
                evaluated_at=_NOW,
            )
        )
        assert res_lim_conflict.status == DecisionStatus.CONFLICTING_EVIDENCE

        res_lim_insuf = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-conf-3",
                identity=_identity(),
                aggregated_result=_aggregated(
                    task_id,
                    limitations=["Insufficient historical baseline records."],
                ),
                evaluated_at=_NOW,
            )
        )
        assert res_lim_insuf.status == DecisionStatus.INSUFFICIENT_EVIDENCE

    def test_restricted_and_unsupported_actions_blocked_even_for_admin(self) -> None:
        task_id = uuid4()
        admin = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)

        for cat in RestrictedActionCategory:
            res = self.engine.evaluate(
                DecisionRequest(
                    task_id=task_id,
                    correlation_id="corr-rest-1",
                    identity=admin,
                    aggregated_result=_aggregated(task_id),
                    requested_action_hint=cat.value,
                    evaluated_at=_NOW,
                )
            )
            assert res.status == DecisionStatus.ACTION_NOT_PERMITTED
            assert res.selected_action_type is None

        res_unsupported = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-unsup-1",
                identity=admin,
                aggregated_result=_aggregated(task_id),
                requested_action_hint="drop_all_tables",
                evaluated_at=_NOW,
            )
        )
        assert res_unsupported.status == DecisionStatus.ACTION_NOT_PERMITTED

    def test_unknown_source_agent_rejected(self) -> None:
        task_id = uuid4()
        res = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-unk-1",
                identity=_identity(),
                aggregated_result=_aggregated(
                    task_id,
                    data_sources={"rogue_agent": "synthetic_fixture"},
                ),
                evaluated_at=_NOW,
            )
        )
        assert res.status == DecisionStatus.INSUFFICIENT_EVIDENCE
        assert res.reasons[0].code == "unknown_source_agent"

    def test_duplicate_findings_deduplicated(self) -> None:
        task_id = uuid4()
        dup_finding = {
            "source_agent": AgentName.SHERLOCK.value,
            "finding": "Velocity spike across 5 transactions.",
        }
        res = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-dup-1",
                identity=_identity(),
                aggregated_result=_aggregated(
                    task_id,
                    findings=[dup_finding, dict(dup_finding)],
                ),
                evaluated_at=_NOW,
            )
        )
        assert res.status == DecisionStatus.ACTION_JUSTIFIED
        assert len(res.supporting_findings) == 1

    def test_role_and_scope_boundaries(self) -> None:
        task_id = uuid4()
        # Customer denied
        res_cust = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-role-1",
                identity=_identity(DashboardRole.CUSTOMER, DataScope.NONE),
                aggregated_result=_aggregated(task_id),
                evaluated_at=_NOW,
            )
        )
        assert res_cust.status == DecisionStatus.ACTION_NOT_PERMITTED

        # Inactive user denied
        res_inactive = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-role-2",
                identity=_identity(
                    DashboardRole.ADMIN, DataScope.ADMIN_SCOPE, account_status="suspended"
                ),
                aggregated_result=_aggregated(task_id),
                evaluated_at=_NOW,
            )
        )
        assert res_inactive.status == DecisionStatus.ACTION_NOT_PERMITTED

        # Business analyst cannot trigger fraud case
        res_biz_fraud = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-role-3",
                identity=_identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE),
                aggregated_result=_aggregated(task_id),
                evaluated_at=_NOW,
            )
        )
        assert res_biz_fraud.status == DecisionStatus.ACTION_NOT_PERMITTED

        # Risk analyst cannot trigger business report
        res_risk_biz = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-role-4",
                identity=_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
                aggregated_result=_aggregated(
                    task_id,
                    intent=IntentCategory.BUSINESS_INTELLIGENCE,
                    successful_agents=[AgentName.ATLAS],
                    findings=[
                        {
                            "source_agent": AgentName.ATLAS.value,
                            "finding": "Merchant revenue report shows growth.",
                        }
                    ],
                    evidence_references=[
                        {"source_agent": AgentName.ATLAS.value, "reference": "merch-ev-1"}
                    ],
                    metrics={},
                    data_sources={AgentName.ATLAS.value: "synthetic_fixture"},
                ),
                evaluated_at=_NOW,
            )
        )
        assert res_risk_biz.status == DecisionStatus.ACTION_NOT_PERMITTED

    def test_deterministic_repeatability(self) -> None:
        task_id = uuid4()
        req = DecisionRequest(
            task_id=task_id,
            correlation_id="corr-det-1",
            identity=_identity(),
            aggregated_result=_aggregated(task_id),
            evaluated_at=_NOW,
        )
        r1 = self.engine.evaluate(req)
        r2 = self.engine.evaluate(req)
        assert r1.status == r2.status
        assert r1.selected_action_type == r2.selected_action_type
        assert r1.reasons == r2.reasons
        assert r1.evidence_references == r2.evidence_references
        assert r1.rejected_alternatives == r2.rejected_alternatives
        assert r1.evaluated_at == r2.evaluated_at

    def test_invalid_confidence_and_malformed_result_invariants(self) -> None:
        task_id = uuid4()
        with pytest.raises(ValidationError):
            _aggregated(task_id, overall_confidence=1.5)

        # Task ID mismatch fails closed
        res_mismatch = self.engine.evaluate(
            DecisionRequest(
                task_id=uuid4(),
                correlation_id="corr-mal-1",
                identity=_identity(),
                aggregated_result=_aggregated(task_id),
                evaluated_at=_NOW,
            )
        )
        assert res_mismatch.status == DecisionStatus.INSUFFICIENT_EVIDENCE
        assert res_mismatch.reasons[0].code == "task_id_mismatch"

        # DecisionResult invariant: ACTION_JUSTIFIED requires selected_action_type
        with pytest.raises(ValidationError):
            DecisionResult(
                task_id=task_id,
                correlation_id="corr-mal-2",
                status=DecisionStatus.ACTION_JUSTIFIED,
                selected_action_type=None,
                confidence_assessment=ConfidenceAssessment(
                    overall_confidence=0.9,
                    threshold_applied=0.65,
                    meets_threshold=True,
                    evidence_count=1,
                    finding_count=1,
                    conflict_count=0,
                ),
                reasons=[
                    DecisionReason(
                        code="ok",
                        rule_name="test",
                        message="Valid reason message.",
                    )
                ],
                evaluated_at=_NOW,
            )


class TestStep2RemediationHardening:
    def setup_method(self) -> None:
        self.engine = DeterministicDecisionEngine()

    def test_med01_untrusted_hint_cannot_force_action_on_benign_findings(self) -> None:
        task_id = uuid4()
        agg = _aggregated(
            task_id,
            intent=IntentCategory.FINANCIAL_INTELLIGENCE,
            successful_agents=[AgentName.FINN],
            findings=[
                {
                    "source_agent": AgentName.FINN.value,
                    "finding": "Normal activity with no anomalies observed.",
                }
            ],
            evidence_references=[
                {"source_agent": AgentName.FINN.value, "reference": "acct-ev-1"}
            ],
            metrics={},
            data_sources={AgentName.FINN.value: "synthetic_fixture"},
        )
        res = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-med01-1",
                identity=_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE),
                aggregated_result=agg,
                requested_action_hint="escalate_account_review",
                evaluated_at=_NOW,
            )
        )
        assert res.status == DecisionStatus.NO_ACTION_REQUIRED
        assert res.selected_action_type is None
        assert any(
            alt.candidate_action == ActionType.ESCALATE_ACCOUNT_REVIEW.value
            and alt.reason_code == "hint_not_supported_by_evidence"
            for alt in res.rejected_alternatives
        )
        assert any(r.code == "hint_ignored_unsupported_by_evidence" for r in res.reasons)

    def test_med02_negated_findings_and_limitations_and_ambiguity(self) -> None:
        task_id = uuid4()
        # Negated fraud case & velocity phrases must NOT trigger actions
        res_neg = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-med02-1",
                identity=_identity(),
                aggregated_result=_aggregated(
                    task_id,
                    findings=[
                        {
                            "source_agent": AgentName.SHERLOCK.value,
                            "finding": (
                                "No fraud case warranted; velocity is within normal baseline. "
                                "Fraud case is not required."
                            ),
                        }
                    ],
                    metrics={AgentName.SHERLOCK.value: {"risk_score": "12.00"}},
                ),
                evaluated_at=_NOW,
            )
        )
        assert res_neg.status == DecisionStatus.NO_ACTION_REQUIRED
        assert res_neg.selected_action_type is None

        # Negated limitation phrases ("no missing", "no conflicting") must NOT block valid action
        res_neg_lim = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-med02-2",
                identity=_identity(),
                aggregated_result=_aggregated(
                    task_id,
                    limitations=["No missing transactions and no conflicting balances detected."],
                ),
                evaluated_at=_NOW,
            )
        )
        assert res_neg_lim.status == DecisionStatus.ACTION_JUSTIFIED
        assert res_neg_lim.selected_action_type == ActionType.CREATE_FRAUD_CASE

        # Ambiguous finding without structured trigger -> INSUFFICIENT_EVIDENCE
        res_ambig = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-med02-3",
                identity=_identity(),
                aggregated_result=_aggregated(
                    task_id,
                    findings=[
                        {
                            "source_agent": AgentName.SHERLOCK.value,
                            "finding": "Inconclusive pattern; cannot determine risk level.",
                        }
                    ],
                    metrics={},
                ),
                evaluated_at=_NOW,
            )
        )
        assert res_ambig.status == DecisionStatus.INSUFFICIENT_EVIDENCE
        assert res_ambig.selected_action_type is None

    @pytest.mark.parametrize(
        ("risk_score", "expected_status", "expected_action"),
        [
            ("80.00", DecisionStatus.ACTION_JUSTIFIED, ActionType.ESCALATE_ACCOUNT_REVIEW),
            ("70.00", DecisionStatus.ACTION_JUSTIFIED, ActionType.CREATE_FRAUD_CASE),
            ("40.00", DecisionStatus.ACTION_JUSTIFIED, ActionType.FLAG_TRANSACTION_FOR_REVIEW),
            ("39.99", DecisionStatus.NO_ACTION_REQUIRED, None),
        ],
    )
    def test_med02_decimal_risk_score_boundaries(
        self,
        risk_score: str,
        expected_status: DecisionStatus,
        expected_action: ActionType | None,
    ) -> None:
        task_id = uuid4()
        res = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-med02-bound",
                identity=_identity(),
                aggregated_result=_aggregated(
                    task_id,
                    findings=[
                        {
                            "source_agent": AgentName.SHERLOCK.value,
                            "finding": "Transaction assessment completed.",
                        }
                    ],
                    metrics={AgentName.SHERLOCK.value: {"risk_score": risk_score}},
                ),
                evaluated_at=_NOW,
            )
        )
        assert res.status == expected_status
        assert res.selected_action_type == expected_action

    @pytest.mark.parametrize(
        "bad_finding",
        [
            {"finding": "Missing source_agent key."},
            {"source_agent": None, "finding": "None source_agent."},
            {"source_agent": "  ", "finding": "Blank source_agent."},
            {"source_agent": 123, "finding": "Non-string source_agent."},
            {
                "source_agent": "sherlock",
                "source_agents": ["sherlock", "rogue_agent"],
                "finding": "Unknown agent in source_agents list.",
            },
            {
                "source_agent": "sherlock",
                "source_agents": [],
                "finding": "Empty source_agents list.",
            },
        ],
    )
    def test_med03_invalid_finding_source_agent_fails_closed(
        self, bad_finding: dict[str, Any]
    ) -> None:
        task_id = uuid4()
        res = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-med03-1",
                identity=_identity(),
                aggregated_result=_aggregated(task_id, findings=[bad_finding]),
                evaluated_at=_NOW,
            )
        )
        assert res.status == DecisionStatus.INSUFFICIENT_EVIDENCE
        assert res.reasons[0].code == "unknown_source_agent"

    def test_low01_and_low02_evidence_enrichment_and_failed_agent_limitations(self) -> None:
        task_id = uuid4()
        agg = _aggregated(task_id)
        agg = agg.model_copy(update={"failed_agents": [AgentName.ATLAS], "partial_success": True})
        res = self.engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id="corr-low-1",
                identity=_identity(),
                aggregated_result=agg,
                evaluated_at=_NOW,
            )
        )
        assert res.status == DecisionStatus.ACTION_JUSTIFIED
        assert res.evidence_references[0].finding_summary is not None
        assert res.evidence_references[0].metric_value == Decimal("74.50")
        assert any("atlas" in lim.lower() for lim in res.limitations)
