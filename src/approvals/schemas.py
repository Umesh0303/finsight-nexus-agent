"""Phase 8 approval schemas and shared validation helpers."""

import hashlib
import json
import math
import re
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.approvals.catalog import (
    ALLOWLISTED_ACTION_CATALOG,
    ActionType,
    RiskTier,
)
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope
from src.schemas.tasks import AgentName

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9:_\-.]{8,128}$")


def validate_tz_aware_datetime(value: datetime) -> datetime:
    """Ensure a datetime is timezone-aware (rejects naive datetimes)."""
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError("Timestamp must be timezone-aware.")
    return value


def validate_payload_hash_format(value: str) -> str:
    """Ensure a payload hash is a lowercase 64-character SHA-256 hex digest."""
    if not _SHA256_HEX_RE.fullmatch(value):
        raise ValueError("payload_hash must be a 64-character lowercase SHA-256 hex digest.")
    return value


def validate_idempotency_key_format(value: str) -> str:
    """Ensure an idempotency key is well-formed and free of whitespace/control chars."""
    if not _IDEMPOTENCY_KEY_RE.fullmatch(value):
        raise ValueError(
            "idempotency_key must be 8-128 characters using [A-Za-z0-9:_. -] without spaces."
        )
    return value


def validate_non_blank_identifier(value: str, field_name: str = "identifier") -> str:
    """Ensure a resource or correlation identifier is non-empty after stripping."""
    stripped = value.strip()
    if not stripped or stripped != value:
        raise ValueError(f"{field_name} must be non-empty without leading or trailing whitespace.")
    return value


def _validate_canonical_json_value(value: Any, path: str = "payload") -> None:
    """Validate that payload contains only deterministic JSON-safe finite primitives."""
    if value is None or isinstance(value, (bool, int, str)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float value is not permitted at '{path}'.")
        return
    if isinstance(value, list):
        for idx, item in enumerate(value):
            _validate_canonical_json_value(item, f"{path}[{idx}]")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError(
                    f"Dictionary keys must be strings at '{path}', got {type(k).__name__}."
                )
            _validate_canonical_json_value(v, f"{path}.{k}")
        return
    raise ValueError(
        f"Unsupported payload value type '{type(value).__name__}' at '{path}'."
    )


def compute_canonical_payload_hash(
    *,
    action_type: ActionType,
    target_resource_type: str,
    target_resource_id: str,
    permitted_scope: DataScope,
    payload: dict[str, Any],
) -> str:
    """Compute a deterministic SHA-256 hex digest for an action payload."""
    _validate_canonical_json_value(payload)
    canonical = json.dumps(
        {
            "action_type": action_type.value,
            "target_resource_type": target_resource_type,
            "target_resource_id": target_resource_id,
            "permitted_scope": permitted_scope.value,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ApprovalStatus(StrEnum):
    """Lifecycle states for a human-in-the-loop approval request."""

    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class ApprovalMetadata(BaseModel):
    """Immutable provenance and audit metadata attached to an approval request."""

    model_config = ConfigDict(frozen=True)

    correlation_id: str = Field(..., min_length=1, max_length=128)
    task_id: UUID
    source_agent: AgentName
    permitted_scope: DataScope
    requester_role: DashboardRole
    approver_role: DashboardRole | None = None
    is_mock: bool = True
    notes: str | None = Field(default=None, max_length=1000)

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


class ApprovalRequest(BaseModel):
    """Validated data contract for a pending or decided Phase 8 approval request."""

    model_config = ConfigDict(frozen=True)

    approval_id: UUID
    action_id: UUID
    requester_user_id: UUID
    approver_user_id: UUID | None = None
    action_type: ActionType
    risk_tier: RiskTier
    status: ApprovalStatus = ApprovalStatus.PENDING_APPROVAL
    requested_at: datetime
    expires_at: datetime
    approved_at: datetime | None = None
    rejected_at: datetime | None = None
    rejection_reason: str | None = Field(default=None, max_length=1000)
    payload_hash: str
    scope: DataScope
    correlation_id: str = Field(..., min_length=1, max_length=128)
    metadata: ApprovalMetadata

    @field_validator("requested_at", "expires_at", "approved_at", "rejected_at")
    @classmethod
    def _validate_datetimes(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        return validate_tz_aware_datetime(v)

    @field_validator("payload_hash")
    @classmethod
    def _validate_payload_hash(cls, v: str) -> str:
        return validate_payload_hash_format(v)

    @field_validator("correlation_id")
    @classmethod
    def _validate_correlation_id(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "correlation_id")

    @model_validator(mode="after")
    def _validate_invariants(self) -> "ApprovalRequest":
        catalog_entry = ALLOWLISTED_ACTION_CATALOG[self.action_type]
        if self.risk_tier != catalog_entry.risk_tier:
            raise ValueError(
                f"risk_tier '{self.risk_tier}' does not match catalog tier "
                f"'{catalog_entry.risk_tier}' for action '{self.action_type}'."
            )
        if self.scope != self.metadata.permitted_scope:
            raise ValueError("ApprovalRequest.scope must match metadata.permitted_scope.")
        if self.correlation_id != self.metadata.correlation_id:
            raise ValueError(
                "ApprovalRequest.correlation_id must match metadata.correlation_id."
            )
        if self.metadata.source_agent not in catalog_entry.source_agents:
            raise ValueError(
                f"source_agent '{self.metadata.source_agent}' is not permitted for "
                f"'{self.action_type}'."
            )
        if self.metadata.requester_role not in catalog_entry.permitted_roles:
            raise ValueError(
                f"requester_role '{self.metadata.requester_role}' is not permitted for "
                f"'{self.action_type}'."
            )
        if ROLE_TO_SCOPE[self.metadata.requester_role] != self.scope:
            raise ValueError(
                f"scope '{self.scope}' does not match canonical scope for role "
                f"'{self.metadata.requester_role}'."
            )
        if self.scope not in catalog_entry.permitted_scopes:
            raise ValueError(
                f"scope '{self.scope}' is not permitted for '{self.action_type}'."
            )
        if self.metadata.approver_role is not None:
            if self.status not in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
                raise ValueError(
                    f"metadata.approver_role is not allowed in status '{self.status}'."
                )
            if self.metadata.approver_role not in catalog_entry.permitted_roles:
                raise ValueError(
                    f"approver_role '{self.metadata.approver_role}' is not permitted for "
                    f"'{self.action_type}'."
                )
        if self.expires_at <= self.requested_at:
            raise ValueError("expires_at must be strictly after requested_at.")
        if self.approved_at is not None and self.rejected_at is not None:
            raise ValueError("ApprovalRequest cannot have both approved_at and rejected_at.")

        if self.status in {
            ApprovalStatus.PENDING_APPROVAL,
            ApprovalStatus.EXPIRED,
            ApprovalStatus.CANCELLED,
        }:
            if (
                self.approver_user_id is not None
                or self.approved_at is not None
                or self.rejected_at is not None
                or self.rejection_reason is not None
            ):
                raise ValueError(
                    f"Status '{self.status}' must not include approver or decision fields."
                )
        elif self.status == ApprovalStatus.APPROVED:
            if self.approved_at is None or self.approver_user_id is None:
                raise ValueError("Approved requests require approved_at and approver_user_id.")
            if self.rejected_at is not None or self.rejection_reason is not None:
                raise ValueError("Approved requests must not include rejection fields.")
            if self.approver_user_id == self.requester_user_id:
                raise ValueError("Self-approval is prohibited for Tier 1 and Tier 2 actions.")
            if not (self.requested_at <= self.approved_at <= self.expires_at):
                raise ValueError(
                    "approved_at must be between requested_at and expires_at (inclusive)."
                )
        elif self.status == ApprovalStatus.REJECTED:
            if self.rejected_at is None or self.approver_user_id is None:
                raise ValueError("Rejected requests require rejected_at and approver_user_id.")
            if self.approved_at is not None:
                raise ValueError("Rejected requests must not include approved_at.")
            if self.approver_user_id == self.requester_user_id:
                raise ValueError("Self-rejection is not a valid approval decision.")
            if not self.rejection_reason or len(self.rejection_reason.strip()) < 3:
                raise ValueError(
                    "Rejected requests require a non-empty rejection_reason (min 3 chars)."
                )
            if not (self.requested_at <= self.rejected_at <= self.expires_at):
                raise ValueError(
                    "rejected_at must be between requested_at and expires_at (inclusive)."
                )
        return self


class ApprovalDecision(BaseModel):
    """Validated human approval or rejection decision payload."""

    model_config = ConfigDict(frozen=True)

    action_id: UUID
    decision: ApprovalStatus
    approver_user_id: UUID
    expected_payload_hash: str
    decided_at: datetime
    rejection_reason: str | None = Field(default=None, max_length=1000)
    correlation_id: str = Field(..., min_length=1, max_length=128)

    @field_validator("decided_at")
    @classmethod
    def _validate_decided_at(cls, v: datetime) -> datetime:
        return validate_tz_aware_datetime(v)

    @field_validator("expected_payload_hash")
    @classmethod
    def _validate_expected_payload_hash(cls, v: str) -> str:
        return validate_payload_hash_format(v)

    @field_validator("correlation_id")
    @classmethod
    def _validate_correlation_id(cls, v: str) -> str:
        return validate_non_blank_identifier(v, "correlation_id")

    @model_validator(mode="after")
    def _validate_decision(self) -> "ApprovalDecision":
        if self.decision not in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
            raise ValueError("ApprovalDecision.decision must be 'approved' or 'rejected'.")
        if self.decision == ApprovalStatus.REJECTED and (
            not self.rejection_reason or len(self.rejection_reason.strip()) < 3
        ):
            raise ValueError(
                "Rejection decision requires a non-empty rejection_reason (min 3 chars)."
            )
        if self.decision == ApprovalStatus.APPROVED and self.rejection_reason is not None:
            raise ValueError("Approved decision must not include a rejection_reason.")
        return self
