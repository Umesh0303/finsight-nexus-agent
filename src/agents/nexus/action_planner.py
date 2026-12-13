"""Phase 8 Step 3: Deterministic Action Planner for NEXUS.

Converts a validated, ACTION_JUSTIFIED DecisionResult (Step 2) into a
strictly typed, catalog-aligned ActionProposal (Step 1). Does not approve
or execute actions, and never delegates authorization to an LLM.
"""

import hashlib
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from src.agents.nexus.decision_engine import DecisionResult, DecisionStatus
from src.approvals.catalog import (
    ALLOWLISTED_ACTION_CATALOG,
    ActionType,
    get_default_approval_ttl,
    is_restricted_action,
)
from src.approvals.schemas import (
    compute_canonical_payload_hash,
    validate_non_blank_identifier,
    validate_tz_aware_datetime,
)
from src.execution.schemas import ActionProposal
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope, IdentityContext

_SAFE_RESOURCE_ID_RE = re.compile(r"^[A-Za-z0-9:_\-.]{1,128}$")


class ActionPlanningError(ValueError):
    """Raised when a DecisionResult cannot be safely planned into an ActionProposal."""

    def __init__(self, message: str, *, reason_code: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


def _validate_safe_resource_id(value: str, field_name: str = "resource_id") -> str:
    stripped = validate_non_blank_identifier(value, field_name)
    if not _SAFE_RESOURCE_ID_RE.fullmatch(stripped):
        raise ValueError(
            f"{field_name} must be 1-128 characters matching [A-Za-z0-9:_.-]."
        )
    return stripped


class GenerateFinancialReportParams(BaseModel):
    """Strict parameters for ActionType.GENERATE_FINANCIAL_REPORT."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    report_scope: Literal["customer", "portfolio"]
    period_label: str = Field(..., min_length=2, max_length=64)
    include_sections: list[str] = Field(..., min_length=1)

    @field_validator("period_label")
    @classmethod
    def _validate_period(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "period_label")

    @field_validator("include_sections")
    @classmethod
    def _validate_sections(cls, v: list[str]) -> list[str]:
        return [validate_non_blank_identifier(item, "include_sections_item") for item in v]


class GenerateBusinessReportParams(BaseModel):
    """Strict parameters for ActionType.GENERATE_BUSINESS_REPORT."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    report_scope: Literal["merchant", "segment", "portfolio"]
    period_label: str = Field(..., min_length=2, max_length=64)
    include_sections: list[str] = Field(..., min_length=1)

    @field_validator("period_label")
    @classmethod
    def _validate_period(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "period_label")

    @field_validator("include_sections")
    @classmethod
    def _validate_sections(cls, v: list[str]) -> list[str]:
        return [validate_non_blank_identifier(item, "include_sections_item") for item in v]


class FlagTransactionForReviewParams(BaseModel):
    """Strict parameters for ActionType.FLAG_TRANSACTION_FOR_REVIEW."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    transaction_id: str = Field(..., min_length=1, max_length=128)
    reason_code: str = Field(..., min_length=3, max_length=128)
    severity: Literal["low", "medium", "high"]

    @field_validator("transaction_id")
    @classmethod
    def _validate_txn_id(cls, v: str) -> str:
        return _validate_safe_resource_id(v, "transaction_id")

    @field_validator("reason_code")
    @classmethod
    def _validate_reason_code(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "reason_code")


class CreateFraudCaseParams(BaseModel):
    """Strict parameters for ActionType.CREATE_FRAUD_CASE."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_title: str = Field(..., min_length=5, max_length=200)
    severity: Literal["medium", "high", "critical"]
    suspect_transaction_ids: list[str] = Field(..., min_length=1)

    @field_validator("case_title")
    @classmethod
    def _validate_title(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "case_title")

    @field_validator("suspect_transaction_ids")
    @classmethod
    def _validate_txn_ids(cls, v: list[str]) -> list[str]:
        return [_validate_safe_resource_id(item, "suspect_transaction_id") for item in v]


class EscalateAccountReviewParams(BaseModel):
    """Strict parameters for ActionType.ESCALATE_ACCOUNT_REVIEW."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    account_id: str = Field(..., min_length=1, max_length=128)
    escalation_reason: str = Field(..., min_length=5, max_length=500)
    priority: Literal["high", "urgent"]

    @field_validator("account_id")
    @classmethod
    def _validate_account_id(cls, v: str) -> str:
        return _validate_safe_resource_id(v, "account_id")

    @field_validator("escalation_reason")
    @classmethod
    def _validate_reason(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "escalation_reason")


_ACTION_PARAM_SCHEMAS: dict[ActionType, type[BaseModel]] = {
    ActionType.GENERATE_FINANCIAL_REPORT: GenerateFinancialReportParams,
    ActionType.GENERATE_BUSINESS_REPORT: GenerateBusinessReportParams,
    ActionType.FLAG_TRANSACTION_FOR_REVIEW: FlagTransactionForReviewParams,
    ActionType.CREATE_FRAUD_CASE: CreateFraudCaseParams,
    ActionType.ESCALATE_ACCOUNT_REVIEW: EscalateAccountReviewParams,
}

_ACTION_PLAN_TEMPLATES: dict[ActionType, tuple[str, str, list[str]]] = {
    ActionType.GENERATE_FINANCIAL_REPORT: (
        "Financial summary report artifact generated for authorized scope.",
        "Read-only report generation; no customer accounts or balances modified.",
        ["report_artifact_created", "payload_hash_verified"],
    ),
    ActionType.GENERATE_BUSINESS_REPORT: (
        "Business intelligence report artifact generated for authorized scope.",
        "Read-only BI report generation; no merchant or customer state modified.",
        ["bi_report_artifact_created", "merchant_scope_verified"],
    ),
    ActionType.FLAG_TRANSACTION_FOR_REVIEW: (
        "Target transaction flagged for manual analyst review.",
        "Attaches review flag only; does not block, freeze, or reverse transaction.",
        ["transaction_review_flag_recorded", "correlation_id_linked"],
    ),
    ActionType.CREATE_FRAUD_CASE: (
        "Formal fraud investigation case opened with validated evidence.",
        "Creates investigation ticket only; no customer funds or access altered.",
        ["fraud_case_record_created", "evidence_references_linked"],
    ),
    ActionType.ESCALATE_ACCOUNT_REVIEW: (
        "Account escalated to senior risk review queue.",
        "Queues compliance review only; does not freeze or restrict customer account.",
        ["account_escalation_ticket_created", "target_account_linked"],
    ),
}


class ActionPlanRequest(BaseModel):
    """Validated input contract for DeterministicActionPlanner."""

    model_config = ConfigDict(frozen=True)

    decision_result: DecisionResult
    identity: IdentityContext
    target_resource_id: str = Field(..., min_length=1, max_length=128)
    proposed_parameters: dict[str, Any] = Field(default_factory=dict)
    planned_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    action_id: UUID | None = None

    @field_validator("target_resource_id")
    @classmethod
    def _validate_target_id(cls, v: str) -> str:
        return _validate_safe_resource_id(v, "target_resource_id")

    @field_validator("planned_at")
    @classmethod
    def _validate_planned_at(cls, v: datetime) -> datetime:
        return validate_tz_aware_datetime(v)


class DeterministicActionPlanner:
    """Builds validated, catalog-aligned ActionProposal contracts from DecisionResult."""

    def plan(self, request: ActionPlanRequest) -> ActionProposal:
        """Convert an ACTION_JUSTIFIED DecisionResult into an ActionProposal."""
        try:
            decision = DecisionResult.model_validate(request.decision_result)
        except ValidationError as exc:
            raise ActionPlanningError(
                f"Malformed DecisionResult: {exc.error_count()} validation error(s).",
                reason_code="malformed_decision_result",
            ) from exc

        if decision.status != DecisionStatus.ACTION_JUSTIFIED:
            raise ActionPlanningError(
                f"Cannot plan action for decision status '{decision.status.value}'.",
                reason_code="decision_not_justified",
            )
        if decision.selected_action_type is None:
            raise ActionPlanningError(
                "DecisionResult is missing selected_action_type.",
                reason_code="missing_selected_action",
            )
        if not decision.evidence_references:
            raise ActionPlanningError(
                "DecisionResult has no evidence_references.",
                reason_code="missing_evidence",
            )
        if not decision.confidence_assessment.meets_threshold:
            raise ActionPlanningError(
                "DecisionResult confidence does not meet required threshold.",
                reason_code="confidence_below_threshold",
            )
        if not decision.is_mock:
            raise ActionPlanningError(
                "Phase 8 initial planner only supports mock-provenance decisions (is_mock=True).",
                reason_code="non_mock_decision_not_supported",
            )

        action_type = decision.selected_action_type
        if is_restricted_action(action_type.value):
            raise ActionPlanningError(
                f"Action '{action_type.value}' is permanently restricted.",
                reason_code="restricted_action_prohibited",
            )
        catalog_entry = ALLOWLISTED_ACTION_CATALOG.get(action_type)
        if catalog_entry is None:
            raise ActionPlanningError(
                f"Action '{action_type.value}' is not in ALLOWLISTED_ACTION_CATALOG.",
                reason_code="unsupported_action_type",
            )

        # Trusted identity, role, and scope validation
        identity = request.identity
        if (
            identity.account_status != "active"
            or identity.role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
            or identity.authorized_scope == DataScope.NONE
        ):
            raise ActionPlanningError(
                f"Identity role '{identity.role.value}' with status '{identity.account_status}' "
                "is not authorized to plan actions.",
                reason_code="unauthorized_identity",
            )
        if identity.role not in catalog_entry.permitted_roles:
            raise ActionPlanningError(
                f"Role '{identity.role.value}' is not permitted for '{action_type.value}'.",
                reason_code="role_not_permitted",
            )
        if (
            ROLE_TO_SCOPE[identity.role] != identity.authorized_scope
            or identity.authorized_scope not in catalog_entry.permitted_scopes
        ):
            raise ActionPlanningError(
                f"Scope '{identity.authorized_scope.value}' is not permitted for "
                f"'{action_type.value}'.",
                reason_code="scope_not_permitted",
            )

        # Source-agent provenance validation
        authorized_sources = [a for a in decision.source_agents if a in catalog_entry.source_agents]
        if not authorized_sources:
            raise ActionPlanningError(
                f"Decision source agents lack an authorized provenance agent for "
                f"'{action_type.value}'.",
                reason_code="invalid_source_agent_provenance",
            )
        primary_source_agent = authorized_sources[0]

        # Strict action-specific parameter validation
        param_schema = _ACTION_PARAM_SCHEMAS[action_type]
        try:
            validated_params = param_schema.model_validate(request.proposed_parameters)
        except ValidationError as exc:
            raise ActionPlanningError(
                f"Invalid parameters for '{action_type.value}': {exc.error_count()} error(s).",
                reason_code="invalid_action_parameters",
            ) from exc

        # Cross-check target_resource_id against action parameter resource identifiers
        if (
            isinstance(validated_params, FlagTransactionForReviewParams)
            and validated_params.transaction_id != request.target_resource_id
        ):
            raise ActionPlanningError(
                "target_resource_id does not match proposed_parameters.transaction_id.",
                reason_code="target_resource_mismatch",
            )
        if (
            isinstance(validated_params, EscalateAccountReviewParams)
            and validated_params.account_id != request.target_resource_id
        ):
            raise ActionPlanningError(
                "target_resource_id does not match proposed_parameters.account_id.",
                reason_code="target_resource_mismatch",
            )

        # Validate & normalize business justification before constructing ActionProposal
        raw_justification = "; ".join(
            r.message.strip() for r in decision.reasons if r.message.strip()
        )
        justification = " ".join(raw_justification.split())
        if len(justification) < 5:
            raise ActionPlanningError(
                "Decision reasons do not provide a valid business justification "
                "(min 5 characters).",
                reason_code="invalid_business_justification",
            )
        if len(justification) > 2000:
            raise ActionPlanningError(
                "Combined decision reasons exceed maximum business justification "
                "length (2000 characters).",
                reason_code="justification_too_long",
            )

        canonical_params = validated_params.model_dump(mode="json")
        payload_hash = compute_canonical_payload_hash(
            action_type=action_type,
            target_resource_type=catalog_entry.required_resource_type.value,
            target_resource_id=request.target_resource_id,
            permitted_scope=identity.authorized_scope,
            payload=canonical_params,
        )

        action_id = request.action_id or uuid5(
            NAMESPACE_URL,
            f"{identity.user_id}:{decision.task_id}:{decision.decision_id}:"
            f"{action_type.value}:{request.target_resource_id}:{payload_hash}",
        )
        idem_seed = (
            f"{identity.user_id}:{decision.task_id}:{action_type.value}:"
            f"{request.target_resource_id}:{payload_hash}"
        )
        idem_digest = hashlib.sha256(idem_seed.encode("utf-8")).hexdigest()[:32]
        idempotency_key = f"p8:{identity.user_id.hex[:8]}:{action_type.value}:{idem_digest}"
        expires_at = request.planned_at + get_default_approval_ttl(action_type)

        expected_outcome, potential_impact, verification_criteria = _ACTION_PLAN_TEMPLATES[
            action_type
        ]
        evidence_refs = [ev.reference for ev in decision.evidence_references]

        return ActionProposal(
            action_id=action_id,
            task_id=decision.task_id,
            correlation_id=decision.correlation_id,
            action_type=action_type,
            risk_tier=catalog_entry.risk_tier,
            description=catalog_entry.description,
            business_justification=justification,
            source_agent=primary_source_agent,
            supporting_evidence=evidence_refs,
            target_resource_type=catalog_entry.required_resource_type,
            target_resource_id=request.target_resource_id,
            permitted_scope=identity.authorized_scope,
            proposed_parameters=canonical_params,
            requester_user_id=identity.user_id,
            requester_role=identity.role,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
            expected_outcome=expected_outcome,
            potential_impact=potential_impact,
            verification_criteria=verification_criteria,
            created_at=request.planned_at,
            expires_at=expires_at,
            is_mock=True,
        )

    def deduplicate_proposals(
        self, proposals: Sequence[ActionProposal]
    ) -> list[ActionProposal]:
        """Collapse exact duplicate ActionProposals; fail closed on conflicting duplicates."""
        unique: list[ActionProposal] = []
        seen_by_key: dict[str, ActionProposal] = {}
        for proposal in proposals:
            existing = seen_by_key.get(proposal.idempotency_key)
            if existing is None:
                seen_by_key[proposal.idempotency_key] = proposal
                unique.append(proposal)
                continue
            if (
                existing.requester_user_id != proposal.requester_user_id
                or existing.payload_hash != proposal.payload_hash
                or existing.action_type != proposal.action_type
                or existing.target_resource_id != proposal.target_resource_id
            ):
                raise ActionPlanningError(
                    "Conflicting ActionProposal detected for duplicate idempotency_key.",
                    reason_code="idempotency_conflict",
                )
        return unique
