"""Phase 8 Step 4: Deterministic Risk & Policy Evaluator.

Evaluates an ActionProposal (Step 3) against the authoritative action catalog,
approved role/authorization matrices, Phase 2 ROLE_AGENT_SCOPE_MATRIX, and
separation-of-duties policies. Never approves or executes actions.
"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from src.api.exceptions import AuthorizationError
from src.approvals.catalog import (
    ALLOWLISTED_ACTION_CATALOG,
    ActionType,
    RiskTier,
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
from src.permissions.controller import PermissionEngine
from src.permissions.policies import ROLE_AGENT_SCOPE_MATRIX


class PolicyEvaluationStatus(StrEnum):
    """Outcome statuses for deterministic risk and policy evaluation."""

    POLICY_ALLOWED = "policy_allowed"
    APPROVAL_REQUIRED = "approval_required"
    POLICY_DENIED = "policy_denied"
    INVALID_PROPOSAL = "invalid_proposal"


class PolicyReason(BaseModel):
    """Structured explanation for a policy evaluation decision."""

    model_config = ConfigDict(frozen=True)

    code: str = Field(..., min_length=2, max_length=128)
    rule_name: str = Field(..., min_length=2, max_length=128)
    message: str = Field(..., min_length=3, max_length=1000)

    @field_validator("code", "rule_name", "message")
    @classmethod
    def _validate_non_blank(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "policy_reason_field")


class PolicyEvaluationRequest(BaseModel):
    """Validated input contract for DeterministicRiskPolicyEvaluator."""

    model_config = ConfigDict(frozen=True)

    proposal: ActionProposal
    identity: IdentityContext
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    proposed_approver_id: UUID | None = None
    proposed_approver_role: DashboardRole | None = None
    seen_idempotency_keys: Mapping[str, tuple[UUID, str]] | None = None

    @field_validator("evaluated_at")
    @classmethod
    def _validate_evaluated_at(cls, v: datetime) -> datetime:
        return validate_tz_aware_datetime(v)


class PolicyEvaluationResult(BaseModel):
    """Immutable policy evaluation result (APPROVAL_REQUIRED is NOT an approval)."""

    model_config = ConfigDict(frozen=True)

    evaluation_id: UUID
    action_id: UUID
    task_id: UUID
    correlation_id: str = Field(..., min_length=1, max_length=128)
    status: PolicyEvaluationStatus
    action_type: ActionType | None = None
    authoritative_risk_tier: RiskTier | None = None
    policy_allowed: bool
    approval_required: bool
    eligible_approver_roles: frozenset[DashboardRole] = frozenset()
    approval_ttl: timedelta | None = None
    separation_of_duties_required: bool = True
    requester_user_id: UUID
    requester_role: DashboardRole
    permitted_scope: DataScope
    payload_hash: str | None = None
    policy_reasons: list[PolicyReason] = Field(default_factory=list)
    rejection_reasons: list[PolicyReason] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    evaluated_at: datetime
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
    def _validate_invariants(self) -> "PolicyEvaluationResult":
        if self.status in {
            PolicyEvaluationStatus.POLICY_ALLOWED,
            PolicyEvaluationStatus.APPROVAL_REQUIRED,
        }:
            if not self.policy_allowed:
                raise ValueError(f"Status '{self.status}' requires policy_allowed=True.")
            if (
                self.action_type is None
                or self.authoritative_risk_tier is None
                or self.payload_hash is None
            ):
                raise ValueError(
                    f"Status '{self.status}' requires action_type, authoritative_risk_tier, "
                    "and payload_hash."
                )
            if not self.is_mock:
                raise ValueError("Phase 8 initial implementation requires is_mock=True.")
        if self.status == PolicyEvaluationStatus.APPROVAL_REQUIRED:
            if not self.approval_required:
                raise ValueError("APPROVAL_REQUIRED status requires approval_required=True.")
            if self.approval_ttl is None or not self.eligible_approver_roles:
                raise ValueError(
                    "APPROVAL_REQUIRED requires approval_ttl and eligible_approver_roles."
                )
            if not self.separation_of_duties_required:
                raise ValueError(
                    "APPROVAL_REQUIRED requires separation_of_duties_required=True."
                )
        if self.status in {
            PolicyEvaluationStatus.POLICY_DENIED,
            PolicyEvaluationStatus.INVALID_PROPOSAL,
        }:
            if self.policy_allowed:
                raise ValueError(f"Status '{self.status}' requires policy_allowed=False.")
            if not self.rejection_reasons:
                raise ValueError(f"Status '{self.status}' requires non-empty rejection_reasons.")
        return self


class DeterministicRiskPolicyEvaluator:
    """Evaluates ActionProposal policy, risk tier, SoD, and HITL approval requirements."""

    def __init__(self, *, permission_engine: PermissionEngine | None = None) -> None:
        self._permission_engine = permission_engine

    def evaluate(self, request: PolicyEvaluationRequest) -> PolicyEvaluationResult:
        """Deterministically evaluate policy and approval requirements for an ActionProposal."""
        identity = request.identity
        raw_proposal = request.proposal

        # 0. Hard lockout on restricted actions even on unvalidated/constructed proposals
        raw_action_type = getattr(raw_proposal, "action_type", None)
        if isinstance(raw_action_type, str) and is_restricted_action(raw_action_type):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="restricted_action_prohibited",
                rule_name="restricted_action_denylist_gate",
                message=(
                    f"Action '{raw_action_type}' is permanently restricted "
                    "and cannot be approved or executed."
                ),
            )

        # 1. Re-validate proposal structure & catalog alignment (catches model_construct tampering)
        try:
            proposal = ActionProposal.model_validate(raw_proposal)
        except (ValidationError, ValueError, KeyError) as exc:
            detail = (
                f"{exc.error_count()} error(s)."
                if isinstance(exc, ValidationError)
                else str(exc)
            )
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="malformed_proposal",
                rule_name="proposal_schema_gate",
                message=f"Proposal failed structural/catalog validation: {detail}",
            )

        if is_restricted_action(proposal.action_type.value):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="restricted_action_prohibited",
                rule_name="restricted_action_denylist_gate",
                message=(
                    f"Action '{proposal.action_type.value}' is permanently restricted "
                    "and cannot be approved or executed."
                ),
            )

        catalog_entry = ALLOWLISTED_ACTION_CATALOG.get(proposal.action_type)
        if catalog_entry is None:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="unsupported_action_type",
                rule_name="allowlist_catalog_gate",
                message=f"Action '{proposal.action_type.value}' is not in the action catalog.",
            )

        if proposal.risk_tier != catalog_entry.risk_tier:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="risk_tier_tampered",
                rule_name="catalog_risk_tier_gate",
                message="Proposal risk_tier does not match authoritative catalog risk tier.",
            )

        if not proposal.is_mock:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="non_mock_provenance_rejected",
                rule_name="mock_only_provenance_gate",
                message="Phase 8 initial implementation requires is_mock=True.",
            )

        # 2. Strict action-specific parameter validation & canonical SHA-256 payload hash check
        from src.agents.nexus.action_planner import (
            _ACTION_PARAM_SCHEMAS,
            EscalateAccountReviewParams,
            FlagTransactionForReviewParams,
        )

        param_schema = _ACTION_PARAM_SCHEMAS.get(proposal.action_type)
        if param_schema is None:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="missing_parameter_schema",
                rule_name="parameter_schema_gate",
                message=f"No parameter schema registered for '{proposal.action_type.value}'.",
            )

        try:
            validated_params = param_schema.model_validate(proposal.proposed_parameters)
        except ValidationError as exc:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="invalid_action_parameters",
                rule_name="parameter_schema_gate",
                message=(
                    f"Proposal parameters failed schema validation for "
                    f"'{proposal.action_type.value}': {exc.error_count()} error(s)."
                ),
            )

        if (
            isinstance(validated_params, FlagTransactionForReviewParams)
            and validated_params.transaction_id != proposal.target_resource_id
        ):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="target_resource_mismatch",
                rule_name="target_resource_consistency_gate",
                message="Proposal target_resource_id does not match proposed transaction_id.",
            )

        if (
            isinstance(validated_params, EscalateAccountReviewParams)
            and validated_params.account_id != proposal.target_resource_id
        ):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="target_resource_mismatch",
                rule_name="target_resource_consistency_gate",
                message="Proposal target_resource_id does not match proposed account_id.",
            )

        canonical_params = validated_params.model_dump(mode="json")
        try:
            expected_hash = compute_canonical_payload_hash(
                action_type=proposal.action_type,
                target_resource_type=proposal.target_resource_type.value,
                target_resource_id=proposal.target_resource_id,
                permitted_scope=proposal.permitted_scope,
                payload=canonical_params,
            )
        except ValueError as exc:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="invalid_payload_serialization",
                rule_name="payload_hash_integrity_gate",
                message=f"Proposal payload could not be canonically hashed: {exc}",
            )

        if proposal.payload_hash != expected_hash:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="payload_hash_tampered",
                rule_name="payload_hash_integrity_gate",
                message="Proposal payload_hash does not match canonical payload digest.",
            )

        # 3. Expiration, TTL policy & idempotency conflict checks
        if request.evaluated_at >= proposal.expires_at:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="proposal_expired",
                rule_name="proposal_expiration_gate",
                message="ActionProposal has expired and cannot be evaluated for approval.",
            )

        authoritative_ttl = get_default_approval_ttl(proposal.action_type)
        if proposal.expires_at > proposal.created_at + authoritative_ttl:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                code="excessive_proposal_ttl",
                rule_name="server_ttl_policy_gate",
                message=(
                    f"Proposal TTL exceeds authoritative {authoritative_ttl} limit for "
                    f"'{proposal.action_type.value}'."
                ),
            )

        if request.seen_idempotency_keys is not None:
            prior = request.seen_idempotency_keys.get(proposal.idempotency_key)
            if prior is not None and prior != (proposal.requester_user_id, proposal.payload_hash):
                return self._deny_or_invalid(
                    request=request,
                    status=PolicyEvaluationStatus.INVALID_PROPOSAL,
                    code="conflicting_idempotency_key",
                    rule_name="idempotency_integrity_gate",
                    message=(
                        "Idempotency key conflicts with an existing proposal having a different "
                        "requester or payload hash."
                    ),
                )

        # 4. Trusted IdentityContext & requester consistency checks
        if (
            identity.account_status != "active"
            or identity.role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
            or identity.authorized_scope == DataScope.NONE
        ):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="unauthorized_identity",
                rule_name="trusted_identity_gate",
                message=(
                    f"Identity role '{identity.role.value}' with status "
                    f"'{identity.account_status}' is denied agent action access."
                ),
            )

        if proposal.requester_user_id != identity.user_id:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="requester_identity_mismatch",
                rule_name="requester_identity_binding_gate",
                message="Proposal requester_user_id does not match trusted IdentityContext.",
            )

        if proposal.requester_role != identity.role:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="requester_role_mismatch",
                rule_name="requester_role_binding_gate",
                message="Proposal requester_role does not match trusted IdentityContext role.",
            )

        if (
            ROLE_TO_SCOPE[identity.role] != identity.authorized_scope
            or proposal.permitted_scope != identity.authorized_scope
        ):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="scope_escalation_denied",
                rule_name="scope_consistency_gate",
                message="Proposal permitted_scope does not match trusted authorized_scope.",
            )

        # 5. Catalog role/scope & Phase 2 ROLE_AGENT_SCOPE_MATRIX alignment
        if (
            identity.role not in catalog_entry.permitted_roles
            or identity.authorized_scope not in catalog_entry.permitted_scopes
        ):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="role_or_scope_not_permitted",
                rule_name="catalog_authorization_gate",
                message=(
                    f"Role '{identity.role.value}' with scope '{identity.authorized_scope.value}' "
                    f"is not permitted for '{proposal.action_type.value}'."
                ),
            )

        role_agents = ROLE_AGENT_SCOPE_MATRIX.get(identity.role, {})
        if (
            proposal.source_agent not in catalog_entry.source_agents
            or proposal.source_agent not in role_agents
            or role_agents[proposal.source_agent] != identity.authorized_scope
        ):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="source_agent_not_authorized",
                rule_name="phase2_role_agent_matrix_gate",
                message=(
                    f"Source agent '{proposal.source_agent.value}' is not authorized for role "
                    f"'{identity.role.value}' and action '{proposal.action_type.value}'."
                ),
            )

        # 6. Separation of Duties & Scope-Isolated Approver Eligibility
        eligible_approver_roles = frozenset(
            r
            for r in catalog_entry.permitted_roles
            if r not in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
            and (r == DashboardRole.ADMIN or ROLE_TO_SCOPE[r] == proposal.permitted_scope)
        )
        if not eligible_approver_roles:
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="no_eligible_approver_roles",
                rule_name="approver_eligibility_gate",
                message="No eligible approver roles exist for this action; failing closed.",
            )

        if (
            request.proposed_approver_id is not None
            and request.proposed_approver_id == identity.user_id
        ):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="self_approval_prohibited",
                rule_name="separation_of_duties_gate",
                message="Self-approval is strictly prohibited for Tier 1 and Tier 2 actions.",
            )

        if request.proposed_approver_role is not None and (
            request.proposed_approver_role not in eligible_approver_roles
        ):
            return self._deny_or_invalid(
                request=request,
                status=PolicyEvaluationStatus.POLICY_DENIED,
                code="unauthorized_approver_role",
                rule_name="approver_role_matrix_gate",
                message=(
                    f"Approver role '{request.proposed_approver_role.value}' is not authorized "
                    f"to approve '{proposal.action_type.value}'."
                ),
            )

        # 7. Policy passes -> APPROVAL_REQUIRED (never approves or executes!)
        eval_id = uuid5(
            NAMESPACE_URL,
            f"policy:{proposal.action_id}:{identity.user_id}:{proposal.payload_hash}:"
            f"{request.evaluated_at.isoformat()}",
        )
        return PolicyEvaluationResult(
            evaluation_id=eval_id,
            action_id=proposal.action_id,
            task_id=proposal.task_id,
            correlation_id=proposal.correlation_id,
            status=PolicyEvaluationStatus.APPROVAL_REQUIRED,
            action_type=proposal.action_type,
            authoritative_risk_tier=catalog_entry.risk_tier,
            policy_allowed=True,
            approval_required=True,
            eligible_approver_roles=eligible_approver_roles,
            approval_ttl=authoritative_ttl,
            separation_of_duties_required=True,
            requester_user_id=identity.user_id,
            requester_role=identity.role,
            permitted_scope=identity.authorized_scope,
            payload_hash=proposal.payload_hash,
            policy_reasons=[
                PolicyReason(
                    code="policy_validated_approval_required",
                    rule_name="hitl_approval_gate",
                    message=(
                        f"Action '{proposal.action_type.value}' ({catalog_entry.risk_tier.value}) "
                        f"satisfies policy and requires human approval within {authoritative_ttl} "
                        "with separation of duties."
                    ),
                )
            ],
            rejection_reasons=[],
            limitations=[
                "APPROVAL_REQUIRED is a policy gate result only, not a human approval.",
                "Resource ownership and scope must be revalidated immediately before execution.",
                "Mock-only execution restriction applies (is_mock=True).",
            ],
            evaluated_at=request.evaluated_at,
            is_mock=True,
        )

    async def evaluate_with_permission_engine(
        self, request: PolicyEvaluationRequest
    ) -> PolicyEvaluationResult:
        """Run deterministic policy evaluation and invoke Phase 2 PermissionEngine audit."""
        result = self.evaluate(request)
        if (
            self._permission_engine is not None
            and result.policy_allowed
            and result.action_type is not None
        ):
            try:
                await self._permission_engine.authorize_agent(
                    identity=request.identity,
                    agent=request.proposal.source_agent,
                    issued_by="nexus_orchestrator",
                )
            except AuthorizationError:
                return self._deny_or_invalid(
                    request=request,
                    status=PolicyEvaluationStatus.POLICY_DENIED,
                    code="permission_engine_denied",
                    rule_name="phase2_permission_engine_gate",
                    message="Authorization denied by Phase 2 PermissionEngine.",
                )
        return result

    def _deny_or_invalid(
        self,
        *,
        request: PolicyEvaluationRequest,
        status: PolicyEvaluationStatus,
        code: str,
        rule_name: str,
        message: str,
    ) -> PolicyEvaluationResult:
        proposal = request.proposal
        identity = request.identity
        eval_id = uuid5(
            NAMESPACE_URL,
            f"policy:{getattr(proposal, 'action_id', 'unknown')}:{identity.user_id}:"
            f"{code}:{request.evaluated_at.isoformat()}",
        )
        raw_action = getattr(proposal, "action_type", None)
        safe_action_type = raw_action if isinstance(raw_action, ActionType) else None
        return PolicyEvaluationResult(
            evaluation_id=eval_id,
            action_id=proposal.action_id,
            task_id=proposal.task_id,
            correlation_id=proposal.correlation_id,
            status=status,
            action_type=safe_action_type,
            authoritative_risk_tier=None,
            policy_allowed=False,
            approval_required=False,
            eligible_approver_roles=frozenset(),
            approval_ttl=None,
            separation_of_duties_required=True,
            requester_user_id=identity.user_id,
            requester_role=identity.role,
            permitted_scope=identity.authorized_scope,
            payload_hash=getattr(proposal, "payload_hash", None),
            policy_reasons=[],
            rejection_reasons=[
                PolicyReason(
                    code=code,
                    rule_name=rule_name,
                    message=message,
                )
            ],
            limitations=[
                "Proposal denied or invalid under fail-closed policy evaluation.",
            ],
            evaluated_at=request.evaluated_at,
            is_mock=True,
        )
