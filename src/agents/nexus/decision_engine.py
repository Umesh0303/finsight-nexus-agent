"""Phase 8 Step 2: Deterministic Decision Engine for NEXUS.

Evaluates validated Phase 7 AggregatedTaskResult outputs using explicit,
auditable, deterministic rules to decide whether an allowlisted Phase 8
action is justified. Never delegates authorization to an LLM.
"""

import contextlib
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.agents.nexus.schemas import AggregatedTaskResult, IntentCategory
from src.approvals.catalog import (
    ALLOWLISTED_ACTION_CATALOG,
    ActionType,
    is_restricted_action,
)
from src.approvals.schemas import (
    validate_non_blank_identifier,
    validate_tz_aware_datetime,
)
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope, IdentityContext
from src.schemas.tasks import AgentName

_VALID_AGENT_NAMES = {a.value for a in AgentName}

_NEGATED_LIMITATION_PATTERNS = (
    re.compile(
        r"\b(?:no|not|without|zero|never)\s+(?:any\s+)?"
        r"(?:missing|insufficient|unavailable|conflicting|contradictory|inconsistent|mismatch\w*)\b"
    ),
)
_BLOCKING_INSUFFICIENT_RE = re.compile(
    r"\b(?:insufficient|missing|unavailable|no\s+data|unable\s+to\s+verify)\b"
)
_BLOCKING_CONFLICT_RE = re.compile(
    r"\b(?:contradict\w*|conflict\w*|inconsistent|mismatch\w*)\b"
)
_AMBIGUOUS_FINDING_RE = re.compile(
    r"\b(?:ambiguous|inconclusive|unclear|unconfirmed|cannot\s+determine|indeterminate)\b"
)
_NEGATED_ACTION_RE = re.compile(
    r"\b(?:no|not|without|never|none|zero)\b[^.!;]{0,40}"
    r"\b(?:anomal(?:y|ies)|suspicious|fraud\s+case|escalat\w*|velocity|duplicate|flag\w*)\b"
    r"|\b(?:fraud\s+case|escalation|review\s+flag|report)\s+(?:is\s+)?not\s+"
    r"(?:warranted|required|needed|justified)\b"
)
_INFORMATIONAL_ONLY_RE = re.compile(
    r"\b(?:no\s+anomalies|no\s+suspicious|normal\s+activity|healthy\s+cash\s+flow|"
    r"informational\s+only|within\s+normal\s+baseline)\b"
)


class DecisionStatus(StrEnum):
    """Deterministic outcome classification for Phase 8 Decision Engine."""

    ACTION_JUSTIFIED = "action_justified"
    NO_ACTION_REQUIRED = "no_action_required"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    ACTION_NOT_PERMITTED = "action_not_permitted"


class DecisionReason(BaseModel):
    """Structured explanation for a deterministic decision."""

    model_config = ConfigDict(frozen=True)

    code: str = Field(..., min_length=2, max_length=128)
    rule_name: str = Field(..., min_length=2, max_length=128)
    message: str = Field(..., min_length=3, max_length=1000)

    @field_validator("code", "rule_name", "message")
    @classmethod
    def _validate_non_blank(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "decision_reason_field")


class DecisionEvidence(BaseModel):
    """Traceable evidence item evaluated by the Decision Engine."""

    model_config = ConfigDict(frozen=True)

    reference: str = Field(..., min_length=1, max_length=256)
    source_agent: AgentName
    finding_summary: str | None = Field(default=None, max_length=1000)
    metric_value: Decimal | None = None

    @field_validator("reference")
    @classmethod
    def _validate_reference(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "reference")


class RejectedAlternative(BaseModel):
    """Candidate or hinted action that was evaluated and rejected."""

    model_config = ConfigDict(frozen=True)

    candidate_action: str = Field(..., min_length=1, max_length=128)
    reason_code: str = Field(..., min_length=2, max_length=128)
    explanation: str = Field(..., min_length=3, max_length=1000)


class ConfidenceAssessment(BaseModel):
    """Deterministic confidence and evidence-completeness summary."""

    model_config = ConfigDict(frozen=True)

    overall_confidence: float = Field(..., ge=0.0, le=1.0)
    threshold_applied: float = Field(..., ge=0.0, le=1.0)
    meets_threshold: bool
    evidence_count: int = Field(..., ge=0)
    finding_count: int = Field(..., ge=0)
    conflict_count: int = Field(..., ge=0)


class DecisionRequest(BaseModel):
    """Validated input contract for the Deterministic Decision Engine."""

    model_config = ConfigDict(frozen=True)

    task_id: UUID
    correlation_id: str = Field(..., min_length=1, max_length=128)
    identity: IdentityContext
    aggregated_result: AggregatedTaskResult
    requested_action_hint: str | None = Field(default=None, max_length=128)
    min_confidence_threshold: float = Field(default=0.65, ge=0.0, le=1.0)
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("correlation_id")
    @classmethod
    def _validate_correlation_id(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "correlation_id")

    @field_validator("evaluated_at")
    @classmethod
    def _validate_evaluated_at(cls, v: datetime) -> datetime:
        return validate_tz_aware_datetime(v)


class DecisionResult(BaseModel):
    """Auditable output contract produced by the Deterministic Decision Engine."""

    model_config = ConfigDict(frozen=True)

    decision_id: UUID = Field(default_factory=uuid4)
    task_id: UUID
    correlation_id: str = Field(..., min_length=1, max_length=128)
    status: DecisionStatus
    selected_action_type: ActionType | None = None
    supporting_findings: list[dict[str, Any]] = Field(default_factory=list)
    evidence_references: list[DecisionEvidence] = Field(default_factory=list)
    confidence_assessment: ConfidenceAssessment
    rejected_alternatives: list[RejectedAlternative] = Field(default_factory=list)
    reasons: list[DecisionReason] = Field(..., min_length=1)
    limitations: list[str] = Field(default_factory=list)
    evaluated_at: datetime
    source_agents: list[AgentName] = Field(default_factory=list)
    is_mock: bool = True

    @field_validator("evaluated_at")
    @classmethod
    def _validate_evaluated_at(cls, v: datetime) -> datetime:
        return validate_tz_aware_datetime(v)

    @field_validator("correlation_id")
    @classmethod
    def _validate_correlation_id(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "correlation_id")

    @model_validator(mode="after")
    def _validate_decision_invariants(self) -> "DecisionResult":
        if self.status == DecisionStatus.ACTION_JUSTIFIED:
            if self.selected_action_type is None:
                raise ValueError(
                    "DecisionStatus.ACTION_JUSTIFIED requires selected_action_type."
                )
            if not self.evidence_references:
                raise ValueError(
                    "DecisionStatus.ACTION_JUSTIFIED requires non-empty evidence_references."
                )
            if not self.confidence_assessment.meets_threshold:
                raise ValueError(
                    "DecisionStatus.ACTION_JUSTIFIED requires confidence meeting threshold."
                )
        elif self.selected_action_type is not None:
            raise ValueError(
                f"selected_action_type must be None when status is '{self.status}'."
            )
        return self


def _to_decimal(value: Any) -> Decimal | None:
    """Safely convert numeric values to finite Decimal, returning None otherwise."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not dec.is_finite():
        return None
    return dec


class DeterministicDecisionEngine:
    """Rule-based decision engine evaluating validated Phase 7 aggregated outputs."""

    def evaluate(self, request: DecisionRequest) -> DecisionResult:
        """Deterministically evaluate whether an allowlisted action is justified."""
        agg = request.aggregated_result
        identity = request.identity
        limitations = list(dict.fromkeys(agg.limitations))
        if agg.contains_mock_data:
            mock_note = "Underlying analysis includes synthetic/mock data (is_mock=True)."
            if mock_note not in limitations:
                limitations.append(mock_note)

        if agg.failed_agents:
            failed_names = ", ".join(a.value for a in agg.failed_agents)
            partial_note = f"Partial execution: failed or rejected sub-agent(s): {failed_names}."
            if not any(a.value in lim for lim in limitations for a in agg.failed_agents):
                limitations.append(partial_note)

        dedup_findings = self._deduplicate_findings(agg.findings)
        evidence_items, unknown_evidence_agents = self._extract_evidence(agg, dedup_findings)
        conflict_count = len(agg.conflicts) + len(agg.unresolved_conflicts)

        confidence_assessment = ConfidenceAssessment(
            overall_confidence=agg.overall_confidence,
            threshold_applied=request.min_confidence_threshold,
            meets_threshold=agg.overall_confidence >= request.min_confidence_threshold,
            evidence_count=len(evidence_items),
            finding_count=len(dedup_findings),
            conflict_count=conflict_count,
        )

        # 1. Fail-closed server-side identity & role gate
        if (
            identity.account_status != "active"
            or identity.role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
            or identity.authorized_scope == DataScope.NONE
        ):
            return self._build_result(
                request=request,
                status=DecisionStatus.ACTION_NOT_PERMITTED,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=[],
                reasons=[
                    DecisionReason(
                        code="unauthorized_identity_or_role",
                        rule_name="identity_role_gate",
                        message=(
                            f"Role '{identity.role.value}' with status "
                            f"'{identity.account_status}' is not permitted to trigger actions."
                        ),
                    )
                ],
                limitations=limitations,
            )

        # 2. Restricted / unsupported action hint gate (hard lockout)
        hint_action: ActionType | None = None
        if request.requested_action_hint is not None:
            normalized_hint = request.requested_action_hint.strip().lower()
            if is_restricted_action(normalized_hint):
                return self._build_result(
                    request=request,
                    status=DecisionStatus.ACTION_NOT_PERMITTED,
                    selected_action_type=None,
                    findings=dedup_findings,
                    evidence=evidence_items,
                    confidence=confidence_assessment,
                    rejected=[
                        RejectedAlternative(
                            candidate_action=normalized_hint,
                            reason_code="restricted_action_prohibited",
                            explanation="Action is in the permanently restricted Tier 3 denylist.",
                        )
                    ],
                    reasons=[
                        DecisionReason(
                            code="restricted_action_prohibited",
                            rule_name="restricted_action_denylist_gate",
                            message=(
                                f"Requested action '{normalized_hint}' is permanently restricted "
                                "and cannot be authorized."
                            ),
                        )
                    ],
                    limitations=limitations,
                )
            try:
                hint_action = ActionType(normalized_hint)
            except ValueError:
                return self._build_result(
                    request=request,
                    status=DecisionStatus.ACTION_NOT_PERMITTED,
                    selected_action_type=None,
                    findings=dedup_findings,
                    evidence=evidence_items,
                    confidence=confidence_assessment,
                    rejected=[
                        RejectedAlternative(
                            candidate_action=normalized_hint,
                            reason_code="unsupported_action_type",
                            explanation="Action is not in ALLOWLISTED_ACTION_CATALOG.",
                        )
                    ],
                    reasons=[
                        DecisionReason(
                            code="unsupported_action_type",
                            rule_name="allowlist_catalog_gate",
                            message=(
                                f"Requested action '{normalized_hint}' is not in the "
                                "allowlisted Phase 8 action catalog."
                            ),
                        )
                    ],
                    limitations=limitations,
                )

        # 3. Structural & provenance validation
        if agg.task_id != request.task_id:
            return self._build_result(
                request=request,
                status=DecisionStatus.INSUFFICIENT_EVIDENCE,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=[],
                reasons=[
                    DecisionReason(
                        code="task_id_mismatch",
                        rule_name="aggregated_result_integrity_gate",
                        message=(
                            "AggregatedTaskResult.task_id does not match DecisionRequest.task_id."
                        ),
                    )
                ],
                limitations=limitations,
            )

        unknown_agents = self._find_unknown_agents(agg) | unknown_evidence_agents
        if unknown_agents:
            return self._build_result(
                request=request,
                status=DecisionStatus.INSUFFICIENT_EVIDENCE,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=[],
                reasons=[
                    DecisionReason(
                        code="unknown_source_agent",
                        rule_name="source_agent_provenance_gate",
                        message=(
                            "Unrecognized source agent(s) detected in aggregated output: "
                            f"{', '.join(sorted(unknown_agents))}."
                        ),
                    )
                ],
                limitations=limitations,
            )

        if any(issue.get("severity") == "error" for issue in agg.validation_issues):
            return self._build_result(
                request=request,
                status=DecisionStatus.INSUFFICIENT_EVIDENCE,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=[],
                reasons=[
                    DecisionReason(
                        code="validation_errors_present",
                        rule_name="phase7_validation_gate",
                        message="AggregatedTaskResult contains unresolved validation errors.",
                    )
                ],
                limitations=limitations,
            )

        # 4. Conflicting evidence & contradictory limitations gate
        if agg.unresolved_conflicts or agg.conflicts:
            return self._build_result(
                request=request,
                status=DecisionStatus.CONFLICTING_EVIDENCE,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=[],
                reasons=[
                    DecisionReason(
                        code="unresolved_conflicts_detected",
                        rule_name="conflict_resolution_gate",
                        message=(
                            "AggregatedTaskResult contains unresolved cross-agent conflicts; "
                            "automatic action proposal is blocked."
                        ),
                    )
                ],
                limitations=limitations,
            )

        lim_text = self._normalize_limitation_text(limitations)
        if _BLOCKING_CONFLICT_RE.search(lim_text):
            return self._build_result(
                request=request,
                status=DecisionStatus.CONFLICTING_EVIDENCE,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=[],
                reasons=[
                    DecisionReason(
                        code="contradictory_limitations",
                        rule_name="limitation_consistency_gate",
                        message="Limitations indicate contradictory or inconsistent evidence.",
                    )
                ],
                limitations=limitations,
            )

        if _BLOCKING_INSUFFICIENT_RE.search(lim_text):
            return self._build_result(
                request=request,
                status=DecisionStatus.INSUFFICIENT_EVIDENCE,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=[],
                reasons=[
                    DecisionReason(
                        code="insufficient_data_limitation",
                        rule_name="limitation_completeness_gate",
                        message="Limitations indicate missing or insufficient underlying evidence.",
                    )
                ],
                limitations=limitations,
            )

        # 5. Evidence, findings & confidence gate
        if not agg.successful_agents or not dedup_findings or not evidence_items:
            return self._build_result(
                request=request,
                status=DecisionStatus.INSUFFICIENT_EVIDENCE,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=[],
                reasons=[
                    DecisionReason(
                        code="missing_findings_or_evidence",
                        rule_name="evidence_completeness_gate",
                        message=(
                            "Successful agent outputs, supporting findings, and traceable "
                            "evidence references are all required before proposing an action."
                        ),
                    )
                ],
                limitations=limitations,
            )

        if not confidence_assessment.meets_threshold:
            return self._build_result(
                request=request,
                status=DecisionStatus.INSUFFICIENT_EVIDENCE,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=[],
                reasons=[
                    DecisionReason(
                        code="confidence_below_threshold",
                        rule_name="confidence_threshold_gate",
                        message=(
                            f"Overall confidence {agg.overall_confidence:.3f} is below "
                            f"required threshold {request.min_confidence_threshold:.3f}."
                        ),
                    )
                ],
                limitations=limitations,
            )

        # 6. Candidate action selection & role/catalog authorization
        evidence_candidates, has_ambiguous_findings = self._select_candidate_actions(
            agg, dedup_findings
        )
        hint_rejected: list[RejectedAlternative] = []
        extra_reasons: list[DecisionReason] = []

        if hint_action is not None:
            if hint_action in evidence_candidates:
                # Reorder so matching justified candidate is evaluated first, never bypassing rules
                candidates = [hint_action] + [c for c in evidence_candidates if c != hint_action]
            else:
                hint_rejected.append(
                    RejectedAlternative(
                        candidate_action=hint_action.value,
                        reason_code="hint_not_supported_by_evidence",
                        explanation=(
                            f"Hinted action '{hint_action.value}' is not supported by "
                            "validated findings or metrics and was ignored."
                        ),
                    )
                )
                extra_reasons.append(
                    DecisionReason(
                        code="hint_ignored_unsupported_by_evidence",
                        rule_name="untrusted_hint_guard",
                        message=(
                            f"Untrusted action hint '{hint_action.value}' was ignored because "
                            "validated evidence does not support it."
                        ),
                    )
                )
                candidates = evidence_candidates
        else:
            candidates = evidence_candidates

        if not candidates:
            if has_ambiguous_findings:
                return self._build_result(
                    request=request,
                    status=DecisionStatus.INSUFFICIENT_EVIDENCE,
                    selected_action_type=None,
                    findings=dedup_findings,
                    evidence=evidence_items,
                    confidence=confidence_assessment,
                    rejected=hint_rejected,
                    reasons=[
                        DecisionReason(
                            code="ambiguous_findings_insufficient_evidence",
                            rule_name="ambiguity_fail_closed_gate",
                            message=(
                                "Findings contain ambiguous or inconclusive statements without "
                                "structured evidence supporting an action."
                            ),
                        ),
                        *extra_reasons,
                    ],
                    limitations=limitations,
                )
            return self._build_result(
                request=request,
                status=DecisionStatus.NO_ACTION_REQUIRED,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=hint_rejected,
                reasons=[
                    DecisionReason(
                        code="informational_findings_only",
                        rule_name="action_trigger_evaluation",
                        message=(
                            "Validated findings are informational and do not trigger an "
                            "allowlisted operational or reporting action."
                        ),
                    ),
                    *extra_reasons,
                ],
                limitations=limitations,
            )

        selected, rejected = self._authorize_candidates(
            candidates=candidates,
            identity=identity,
            successful_agents=set(agg.successful_agents),
        )
        all_rejected = hint_rejected + rejected
        if selected is None:
            return self._build_result(
                request=request,
                status=DecisionStatus.ACTION_NOT_PERMITTED,
                selected_action_type=None,
                findings=dedup_findings,
                evidence=evidence_items,
                confidence=confidence_assessment,
                rejected=all_rejected,
                reasons=[
                    DecisionReason(
                        code="action_not_permitted_for_role_or_agent",
                        rule_name="catalog_role_scope_gate",
                        message=(
                            "Candidate action(s) are not permitted for role "
                            f"'{identity.role.value}' or lack authorized source agent provenance."
                        ),
                    ),
                    *extra_reasons,
                ],
                limitations=limitations,
            )

        return self._build_result(
            request=request,
            status=DecisionStatus.ACTION_JUSTIFIED,
            selected_action_type=selected,
            findings=dedup_findings,
            evidence=evidence_items,
            confidence=confidence_assessment,
            rejected=all_rejected,
            reasons=[
                DecisionReason(
                    code="action_justified_by_validated_evidence",
                    rule_name="deterministic_decision_rule",
                    message=(
                        f"Action '{selected.value}' is justified by {len(dedup_findings)} "
                        f"validated finding(s) and {len(evidence_items)} evidence reference(s) "
                        f"at confidence {agg.overall_confidence:.3f}."
                    ),
                ),
                *extra_reasons,
            ],
            limitations=limitations,
        )

    def _deduplicate_findings(self, raw_findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        deduped: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in raw_findings:
            text = str(item.get("finding", "")).strip()
            if not text:
                continue
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            deduped.append(dict(item))
        return deduped

    def _normalize_limitation_text(self, limitations: list[str]) -> str:
        combined = " ".join(limitations).lower()
        for pattern in _NEGATED_LIMITATION_PATTERNS:
            combined = pattern.sub(" ", combined)
        return combined

    def _extract_evidence(
        self,
        agg: AggregatedTaskResult,
        dedup_findings: list[dict[str, Any]],
    ) -> tuple[list[DecisionEvidence], set[str]]:
        evidence: list[DecisionEvidence] = []
        unknown_agents: set[str] = set()
        seen_refs: set[tuple[str, str]] = set()

        finding_by_agent: dict[str, str] = {}
        for f in dedup_findings:
            agent_val = f.get("source_agent")
            summary = str(f.get("finding", "")).strip()
            if isinstance(agent_val, str) and agent_val in _VALID_AGENT_NAMES and summary:
                finding_by_agent.setdefault(agent_val, summary)

        for item in agg.evidence_references:
            raw_agent = item.get("source_agent")
            if not isinstance(raw_agent, str) or not raw_agent.strip():
                unknown_agents.add("<missing_or_invalid>")
                continue
            agent_name = raw_agent.strip()
            if agent_name not in _VALID_AGENT_NAMES:
                unknown_agents.add(agent_name)
                continue

            ref = str(item.get("reference", "")).strip()
            if not ref:
                continue
            key = (agent_name, ref)
            if key in seen_refs:
                continue
            seen_refs.add(key)

            raw_summary = item.get("finding_summary")
            finding_summary = (
                str(raw_summary).strip()
                if isinstance(raw_summary, str) and raw_summary.strip()
                else finding_by_agent.get(agent_name)
            )
            metric_val = _to_decimal(item.get("metric_value"))
            if metric_val is None and agent_name == AgentName.SHERLOCK.value:
                sherlock_metrics = agg.metrics.get(AgentName.SHERLOCK.value)
                if isinstance(sherlock_metrics, dict):
                    metric_val = _to_decimal(sherlock_metrics.get("risk_score"))

            evidence.append(
                DecisionEvidence(
                    reference=ref,
                    source_agent=AgentName(agent_name),
                    finding_summary=finding_summary,
                    metric_value=metric_val,
                )
            )
        return evidence, unknown_agents

    def _find_unknown_agents(self, agg: AggregatedTaskResult) -> set[str]:
        unknown: set[str] = set()
        for agent_key in agg.data_sources:
            if not isinstance(agent_key, str) or agent_key.strip() not in _VALID_AGENT_NAMES:
                unknown.add(str(agent_key) if agent_key else "<empty>")
        for item in agg.findings:
            src = item.get("source_agent")
            if not isinstance(src, str) or not src.strip():
                unknown.add("<missing_source_agent>")
            elif src.strip() not in _VALID_AGENT_NAMES:
                unknown.add(src.strip())
            if "source_agents" in item:
                src_list = item.get("source_agents")
                if not isinstance(src_list, list) or not src_list:
                    unknown.add("<invalid_source_agents>")
                else:
                    for entry in src_list:
                        if not isinstance(entry, str) or not entry.strip():
                            unknown.add("<invalid_source_agents_entry>")
                        elif entry.strip() not in _VALID_AGENT_NAMES:
                            unknown.add(entry.strip())
        return unknown

    def _select_candidate_actions(
        self,
        agg: AggregatedTaskResult,
        findings: list[dict[str, Any]],
    ) -> tuple[list[ActionType], bool]:
        findings_text = " ".join(str(f.get("finding", "")) for f in findings).lower()
        recs_text = " ".join(str(r.get("recommendation", "")) for r in agg.recommendations).lower()
        combined_text = f"{findings_text} {recs_text}"
        sanitized_text = _NEGATED_ACTION_RE.sub(" ", combined_text)

        candidates: list[ActionType] = []
        successful = set(agg.successful_agents)

        # Structured action mappings from finding/recommendation metadata if present
        for item in [*findings, *agg.recommendations]:
            rec_action = item.get("recommended_action")
            if isinstance(rec_action, str):
                with contextlib.suppress(ValueError):
                    candidates.append(ActionType(rec_action.strip().lower()))

        if AgentName.SHERLOCK in successful:
            sherlock_metrics = agg.metrics.get(AgentName.SHERLOCK.value, {})
            risk_score = _to_decimal(
                sherlock_metrics.get("risk_score") if isinstance(sherlock_metrics, dict) else None
            )
            if (risk_score is not None and risk_score >= Decimal("80")) or re.search(
                r"\bescalate\b", sanitized_text
            ):
                candidates.append(ActionType.ESCALATE_ACCOUNT_REVIEW)
            if (risk_score is not None and risk_score >= Decimal("70")) or re.search(
                r"\bfraud\s+case\b", sanitized_text
            ):
                candidates.append(ActionType.CREATE_FRAUD_CASE)
            if (risk_score is not None and risk_score >= Decimal("40")) or re.search(
                r"\b(?:anomal(?:y|ies)|suspicious|velocity\s+spike|duplicate\s+transaction|flag)\b",
                sanitized_text,
            ):
                candidates.append(ActionType.FLAG_TRANSACTION_FOR_REVIEW)

        if (
            AgentName.ATLAS in successful
            and agg.intent in {IntentCategory.BUSINESS_INTELLIGENCE, IntentCategory.MULTI_DOMAIN}
            and re.search(
                r"\b(?:business\s+report|merchant\s+report|revenue\s+report|segment\s+report)\b",
                sanitized_text,
            )
        ):
            candidates.append(ActionType.GENERATE_BUSINESS_REPORT)

        if (
            AgentName.FINN in successful
            and agg.intent in {IntentCategory.FINANCIAL_INTELLIGENCE, IntentCategory.MULTI_DOMAIN}
            and re.search(
                r"\b(?:financial\s+report|financial\s+summary|cash\s+flow\s+report|"
                r"spending\s+report)\b",
                sanitized_text,
            )
        ):
            candidates.append(ActionType.GENERATE_FINANCIAL_REPORT)

        deduped = list(dict.fromkeys(candidates))
        if not deduped and _AMBIGUOUS_FINDING_RE.search(findings_text):
            return [], True
        if (
            not deduped
            and _INFORMATIONAL_ONLY_RE.search(findings_text)
            and not recs_text.strip()
        ):
            return [], False
        return deduped, False

    def _authorize_candidates(
        self,
        *,
        candidates: list[ActionType],
        identity: IdentityContext,
        successful_agents: set[AgentName],
    ) -> tuple[ActionType | None, list[RejectedAlternative]]:
        selected: ActionType | None = None
        rejected: list[RejectedAlternative] = []

        for action_type in candidates:
            entry = ALLOWLISTED_ACTION_CATALOG[action_type]
            if identity.role not in entry.permitted_roles:
                rejected.append(
                    RejectedAlternative(
                        candidate_action=action_type.value,
                        reason_code="role_not_permitted",
                        explanation=(
                            f"Role '{identity.role.value}' is not permitted for "
                            f"'{action_type.value}'."
                        ),
                    )
                )
                continue
            if (
                ROLE_TO_SCOPE[identity.role] != identity.authorized_scope
                or identity.authorized_scope not in entry.permitted_scopes
            ):
                rejected.append(
                    RejectedAlternative(
                        candidate_action=action_type.value,
                        reason_code="scope_not_permitted",
                        explanation=(
                            f"Scope '{identity.authorized_scope.value}' is not permitted for "
                            f"'{action_type.value}'."
                        ),
                    )
                )
                continue
            if not (successful_agents & entry.source_agents):
                rejected.append(
                    RejectedAlternative(
                        candidate_action=action_type.value,
                        reason_code="missing_authorized_source_agent",
                        explanation=(
                            f"Action '{action_type.value}' requires findings from one of: "
                            f"{', '.join(sorted(a.value for a in entry.source_agents))}."
                        ),
                    )
                )
                continue

            if selected is None:
                selected = action_type
            else:
                rejected.append(
                    RejectedAlternative(
                        candidate_action=action_type.value,
                        reason_code="superseded_by_higher_priority_action",
                        explanation=(
                            f"Superseded by higher-priority justified action '{selected.value}'."
                        ),
                    )
                )

        return selected, rejected

    def _build_result(
        self,
        *,
        request: DecisionRequest,
        status: DecisionStatus,
        selected_action_type: ActionType | None,
        findings: list[dict[str, Any]],
        evidence: list[DecisionEvidence],
        confidence: ConfidenceAssessment,
        rejected: list[RejectedAlternative],
        reasons: list[DecisionReason],
        limitations: list[str],
    ) -> DecisionResult:
        return DecisionResult(
            task_id=request.task_id,
            correlation_id=request.correlation_id,
            status=status,
            selected_action_type=selected_action_type,
            supporting_findings=findings,
            evidence_references=evidence,
            confidence_assessment=confidence,
            rejected_alternatives=rejected,
            reasons=reasons,
            limitations=limitations,
            evaluated_at=request.evaluated_at,
            source_agents=list(request.aggregated_result.successful_agents),
            is_mock=request.aggregated_result.contains_mock_data,
        )
