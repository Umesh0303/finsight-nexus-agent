"""Phase 8 action proposal, execution, and verification schemas."""

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.approvals.catalog import (
    ALLOWLISTED_ACTION_CATALOG,
    ActionType,
    ExecutionMode,
    ResourceType,
    RiskTier,
)
from src.approvals.schemas import (
    compute_canonical_payload_hash,
    validate_idempotency_key_format,
    validate_non_blank_identifier,
    validate_payload_hash_format,
    validate_tz_aware_datetime,
)
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope
from src.schemas.tasks import AgentName


class ExecutionStatus(StrEnum):
    """Lifecycle states for controlled action execution."""

    PENDING = "pending"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    VERIFICATION_REQUIRED = "verification_required"
    CANCELLED = "cancelled"


class VerificationStatus(StrEnum):
    """Post-execution verification outcome."""

    NOT_RUN = "not_run"
    VERIFIED = "verified"
    FAILED = "failed"
    AMBIGUOUS = "ambiguous"


class ActionProposal(BaseModel):
    """Validated structured action proposal produced by the Action Planner."""

    model_config = ConfigDict(frozen=True)

    action_id: UUID
    task_id: UUID
    correlation_id: str = Field(..., min_length=1, max_length=128)
    action_type: ActionType
    risk_tier: RiskTier
    description: str = Field(..., min_length=5, max_length=1000)
    business_justification: str = Field(..., min_length=5, max_length=2000)
    source_agent: AgentName
    supporting_evidence: list[str] = Field(..., min_length=1)
    target_resource_type: ResourceType
    target_resource_id: str = Field(..., min_length=1, max_length=128)
    permitted_scope: DataScope
    proposed_parameters: dict[str, Any] = Field(default_factory=dict)
    requester_user_id: UUID
    requester_role: DashboardRole
    idempotency_key: str
    payload_hash: str
    expected_outcome: str = Field(..., min_length=3, max_length=1000)
    potential_impact: str = Field(..., min_length=3, max_length=1000)
    verification_criteria: list[str] = Field(..., min_length=1)
    created_at: datetime
    expires_at: datetime
    is_mock: bool = True

    @field_validator("created_at", "expires_at")
    @classmethod
    def _validate_datetimes(cls, v: datetime) -> datetime:
        return validate_tz_aware_datetime(v)

    @field_validator("payload_hash")
    @classmethod
    def _validate_payload_hash(cls, v: str) -> str:
        return validate_payload_hash_format(v)

    @field_validator("idempotency_key")
    @classmethod
    def _validate_idempotency_key(cls, v: str) -> str:
        return validate_idempotency_key_format(v)

    @field_validator("target_resource_id")
    @classmethod
    def _validate_target_resource_id(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "target_resource_id")

    @field_validator("correlation_id")
    @classmethod
    def _validate_correlation_id(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "correlation_id")

    @field_validator("is_mock")
    @classmethod
    def _validate_is_mock(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Phase 8 initial implementation requires is_mock=True.")
        return v

    @model_validator(mode="after")
    def _validate_against_catalog(self) -> "ActionProposal":
        entry = ALLOWLISTED_ACTION_CATALOG[self.action_type]
        if self.risk_tier != entry.risk_tier:
            raise ValueError(
                f"risk_tier '{self.risk_tier}' does not match catalog tier '{entry.risk_tier}'."
            )
        if self.target_resource_type != entry.required_resource_type:
            raise ValueError(
                f"target_resource_type '{self.target_resource_type}' does not match "
                f"required resource type '{entry.required_resource_type}'."
            )
        if self.source_agent not in entry.source_agents:
            raise ValueError(
                f"source_agent '{self.source_agent}' is not permitted for '{self.action_type}'."
            )
        if self.requester_role not in entry.permitted_roles:
            raise ValueError(
                f"requester_role '{self.requester_role}' is not permitted for "
                f"'{self.action_type}'."
            )
        if (
            self.permitted_scope == DataScope.NONE
            or self.permitted_scope not in entry.permitted_scopes
        ):
            raise ValueError(
                f"permitted_scope '{self.permitted_scope}' is not valid for '{self.action_type}'."
            )
        if ROLE_TO_SCOPE[self.requester_role] != self.permitted_scope:
            raise ValueError(
                f"permitted_scope '{self.permitted_scope}' does not match canonical scope "
                f"for role '{self.requester_role}'."
            )
        if self.expires_at <= self.created_at:
            raise ValueError("expires_at must be strictly after created_at.")
        expected_hash = compute_canonical_payload_hash(
            action_type=self.action_type,
            target_resource_type=self.target_resource_type.value,
            target_resource_id=self.target_resource_id,
            permitted_scope=self.permitted_scope,
            payload=self.proposed_parameters,
        )
        if self.payload_hash != expected_hash:
            raise ValueError(
                "payload_hash does not match canonical hash of proposed action payload."
            )
        return self


class ActionExecutionRequest(BaseModel):
    """Validated request contract for executing an approved Phase 8 action."""

    model_config = ConfigDict(frozen=True)

    execution_id: UUID
    action_id: UUID
    approval_id: UUID
    action_type: ActionType
    risk_tier: RiskTier
    target_resource_type: ResourceType
    target_resource_id: str = Field(..., min_length=1, max_length=128)
    proposed_parameters: dict[str, Any] = Field(default_factory=dict)
    requester_user_id: UUID
    approver_user_id: UUID
    permitted_scope: DataScope
    idempotency_key: str
    payload_hash: str
    correlation_id: str = Field(..., min_length=1, max_length=128)
    requested_at: datetime
    execution_mode: ExecutionMode = ExecutionMode.MOCK_ADAPTER
    is_mock: bool = True

    @field_validator("requested_at")
    @classmethod
    def _validate_requested_at(cls, v: datetime) -> datetime:
        return validate_tz_aware_datetime(v)

    @field_validator("payload_hash")
    @classmethod
    def _validate_payload_hash(cls, v: str) -> str:
        return validate_payload_hash_format(v)

    @field_validator("idempotency_key")
    @classmethod
    def _validate_idempotency_key(cls, v: str) -> str:
        return validate_idempotency_key_format(v)

    @field_validator("target_resource_id")
    @classmethod
    def _validate_target_resource_id(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "target_resource_id")

    @field_validator("correlation_id")
    @classmethod
    def _validate_correlation_id(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "correlation_id")

    @field_validator("is_mock")
    @classmethod
    def _validate_is_mock(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Phase 8 initial implementation requires is_mock=True.")
        return v

    @field_validator("execution_mode")
    @classmethod
    def _validate_execution_mode(cls, v: ExecutionMode) -> ExecutionMode:
        if v != ExecutionMode.MOCK_ADAPTER:
            raise ValueError(
                "Phase 8 initial implementation only permits execution_mode='mock_adapter'."
            )
        return v

    @model_validator(mode="after")
    def _validate_execution_invariants(self) -> "ActionExecutionRequest":
        entry = ALLOWLISTED_ACTION_CATALOG[self.action_type]
        if self.approver_user_id == self.requester_user_id:
            raise ValueError("approver_user_id must differ from requester_user_id.")
        if self.risk_tier != entry.risk_tier:
            raise ValueError(
                f"risk_tier '{self.risk_tier}' does not match catalog tier '{entry.risk_tier}'."
            )
        if self.target_resource_type != entry.required_resource_type:
            raise ValueError(
                f"target_resource_type '{self.target_resource_type}' does not match "
                f"required resource type '{entry.required_resource_type}'."
            )
        if (
            self.permitted_scope == DataScope.NONE
            or self.permitted_scope not in entry.permitted_scopes
        ):
            raise ValueError(
                f"permitted_scope '{self.permitted_scope}' is not valid for '{self.action_type}'."
            )
        expected_hash = compute_canonical_payload_hash(
            action_type=self.action_type,
            target_resource_type=self.target_resource_type.value,
            target_resource_id=self.target_resource_id,
            permitted_scope=self.permitted_scope,
            payload=self.proposed_parameters,
        )
        if self.payload_hash != expected_hash:
            raise ValueError(
                "payload_hash does not match canonical hash of execution request payload."
            )
        return self


class VerificationResult(BaseModel):
    """Post-execution verification result against ActionProposal.verification_criteria."""

    model_config = ConfigDict(frozen=True)

    verification_status: VerificationStatus
    checked_at: datetime
    matched_criteria: list[str] = Field(default_factory=list)
    unmatched_criteria: list[str] = Field(default_factory=list)
    details: str | None = Field(default=None, max_length=1000)
    is_mock: bool = True

    @field_validator("checked_at")
    @classmethod
    def _validate_checked_at(cls, v: datetime) -> datetime:
        return validate_tz_aware_datetime(v)

    @field_validator("is_mock")
    @classmethod
    def _validate_is_mock(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Phase 8 initial implementation requires is_mock=True.")
        return v

    @model_validator(mode="after")
    def _validate_verification(self) -> "VerificationResult":
        if self.verification_status == VerificationStatus.VERIFIED and self.unmatched_criteria:
            raise ValueError("Verified result cannot contain unmatched_criteria.")
        return self


class ExecutionOutcome(BaseModel):
    """Structured execution outcome with explicit mock/production provenance."""

    model_config = ConfigDict(frozen=True)

    execution_id: UUID
    action_id: UUID
    approval_id: UUID
    action_type: ActionType
    status: ExecutionStatus
    verification_status: VerificationStatus
    verification_result: VerificationResult | None = None
    idempotency_key: str
    payload_hash: str
    correlation_id: str = Field(..., min_length=1, max_length=128)
    started_at: datetime
    completed_at: datetime | None = None
    failure_reason: str | None = Field(default=None, max_length=1000)
    execution_metadata: dict[str, Any] = Field(default_factory=dict)
    is_mock: bool = True
    execution_mode: ExecutionMode = ExecutionMode.MOCK_ADAPTER

    @field_validator("started_at", "completed_at")
    @classmethod
    def _validate_datetimes(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        return validate_tz_aware_datetime(v)

    @field_validator("payload_hash")
    @classmethod
    def _validate_payload_hash(cls, v: str) -> str:
        return validate_payload_hash_format(v)

    @field_validator("idempotency_key")
    @classmethod
    def _validate_idempotency_key(cls, v: str) -> str:
        return validate_idempotency_key_format(v)

    @field_validator("correlation_id")
    @classmethod
    def _validate_correlation_id(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "correlation_id")

    @field_validator("is_mock")
    @classmethod
    def _validate_is_mock(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Phase 8 initial implementation requires is_mock=True.")
        return v

    @field_validator("execution_mode")
    @classmethod
    def _validate_execution_mode(cls, v: ExecutionMode) -> ExecutionMode:
        if v != ExecutionMode.MOCK_ADAPTER:
            raise ValueError(
                "Phase 8 initial implementation only permits execution_mode='mock_adapter'."
            )
        return v

    @model_validator(mode="after")
    def _validate_outcome_invariants(self) -> "ExecutionOutcome":
        if self.completed_at is not None and self.completed_at < self.started_at:
            raise ValueError("completed_at must be greater than or equal to started_at.")
        if self.verification_result is not None:
            if self.verification_result.verification_status != self.verification_status:
                raise ValueError(
                    "verification_result.verification_status must match "
                    "ExecutionOutcome.verification_status."
                )
            if self.verification_result.is_mock != self.is_mock:
                raise ValueError(
                    "verification_result.is_mock must match ExecutionOutcome.is_mock."
                )
            if self.verification_result.checked_at < self.started_at:
                raise ValueError("verification_result.checked_at cannot precede started_at.")

        if self.status in {ExecutionStatus.PENDING, ExecutionStatus.EXECUTING}:
            if self.completed_at is not None:
                raise ValueError(f"Status '{self.status}' must not include completed_at.")
            if self.failure_reason is not None:
                raise ValueError(f"Status '{self.status}' must not include failure_reason.")
            if self.verification_status != VerificationStatus.NOT_RUN:
                raise ValueError(
                    f"Status '{self.status}' requires verification_status='not_run'."
                )
            if self.verification_result is not None:
                raise ValueError(f"Status '{self.status}' must not include verification_result.")
        elif self.status == ExecutionStatus.COMPLETED:
            if self.completed_at is None:
                raise ValueError("Completed execution requires completed_at.")
            if self.failure_reason is not None:
                raise ValueError("Completed execution must not include failure_reason.")
            if self.verification_status != VerificationStatus.VERIFIED:
                raise ValueError("Completed execution requires verification_status='verified'.")
            if self.verification_result is None:
                raise ValueError("Completed execution requires verification_result.")
        elif self.status == ExecutionStatus.FAILED:
            if self.completed_at is None:
                raise ValueError("Failed execution requires completed_at.")
            if not self.failure_reason or not self.failure_reason.strip():
                raise ValueError("Failed execution requires a non-empty failure_reason.")
            if self.verification_status == VerificationStatus.VERIFIED:
                raise ValueError("Failed execution cannot have verification_status='verified'.")
        elif self.status == ExecutionStatus.VERIFICATION_REQUIRED:
            if self.completed_at is not None:
                raise ValueError(
                    "verification_required status must not include completed_at."
                )
            if self.failure_reason is not None:
                raise ValueError(
                    "verification_required status must not include failure_reason."
                )
            if self.verification_status not in {
                VerificationStatus.AMBIGUOUS,
                VerificationStatus.FAILED,
            }:
                raise ValueError(
                    "verification_required status requires verification_status "
                    "'ambiguous' or 'failed'."
                )
        elif self.status == ExecutionStatus.CANCELLED:
            if self.verification_status != VerificationStatus.NOT_RUN:
                raise ValueError(
                    "Cancelled execution requires verification_status='not_run'."
                )
            if self.verification_result is not None:
                raise ValueError("Cancelled execution must not include verification_result.")
        return self
