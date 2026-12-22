"""Immutable security audit event models and sanitization helpers."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

_FORBIDDEN_KEY_MARKERS = (
    "token",
    "jwt",
    "secret",
    "password",
    "authorization",
    "api_key",
    "cookie",
    "ssn",
    "raw_payload",
)


class AuditEventType(StrEnum):
    """Canonical security audit event types."""

    AUTH_SUCCESS = "auth_success"
    AUTH_FAILURE = "auth_failure"
    IDENTITY_RESOLVED = "identity_resolved"
    IDENTITY_DENIED = "identity_denied"
    AGENT_INVOCATION_ALLOWED = "agent_invocation_allowed"
    AGENT_INVOCATION_DENIED = "agent_invocation_denied"
    TOOL_AUTHORIZATION_ALLOWED = "tool_authorization_allowed"
    TOOL_AUTHORIZATION_DENIED = "tool_authorization_denied"
    DATA_ACCESS_REQUESTED = "data_access_requested"
    DATA_ACCESS_APPROVED = "data_access_approved"
    DATA_ACCESS_DENIED = "data_access_denied"
    INVALID_CUSTOMER_SCOPE = "invalid_customer_scope"
    INVALID_FIELD_REQUEST = "invalid_field_request"
    PERMISSION_VIOLATION = "permission_violation"
    TASK_SUBMITTED = "task_submitted"
    TASK_COMPLETED = "task_completed"
    TASK_FAILED = "task_failed"
    TASK_CANCELLED = "task_cancelled"
    AGENT_STARTED = "agent_started"
    AGENT_COMPLETED = "agent_completed"
    AGENT_SKIPPED = "agent_skipped"
    AGENT_BLOCKED = "agent_blocked"
    AGENT_FAILED = "agent_failed"
    TOOL_INVOKED = "tool_invoked"
    TOOL_COMPLETED = "tool_completed"
    TOOL_FAILED = "tool_failed"
    ACTION_PROPOSED = "action_proposed"
    ACTION_POLICY_DENIED = "action_policy_denied"
    APPROVAL_REQUESTED = "approval_requested"
    ACTION_APPROVED = "action_approved"
    ACTION_REJECTED = "action_rejected"
    ACTION_EXPIRED = "action_expired"
    ACTION_CANCELLED = "action_cancelled"
    ACTION_EXECUTION_STARTED = "action_execution_started"
    ACTION_EXECUTION_COMPLETED = "action_execution_completed"
    ACTION_EXECUTION_FAILED = "action_execution_failed"
    ACTION_VERIFIED = "action_verified"
    ACTION_VERIFICATION_REQUIRED = "action_verification_required"


def sanitize_audit_metadata(raw: dict[str, Any]) -> dict[str, Any]:
    """Strip sensitive keys and Bearer-like values before persisting audit metadata."""
    sanitized: dict[str, Any] = {}
    for key, value in raw.items():
        lowered = key.lower()
        if any(marker in lowered for marker in _FORBIDDEN_KEY_MARKERS):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = sanitize_audit_metadata(value)
        elif isinstance(value, str) and value.lower().startswith("bearer "):
            sanitized[key] = "[REDACTED]"
        else:
            sanitized[key] = value
    return sanitized


class AuditEvent(BaseModel):
    """Immutable security audit record aligned with agent_system.audit_logs."""

    model_config = ConfigDict(frozen=True)

    event_id: UUID = Field(default_factory=uuid4)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    request_id: str
    event_type: AuditEventType
    user_id: UUID | None = None
    canonical_role: str | None = None
    requesting_agent: str | None = None
    requested_tool: str | None = None
    customer_ref: str | None = None
    access_decision: Literal["ALLOW", "DENY", "INFO"]
    reason_code: str
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("metadata", mode="before")
    @classmethod
    def _sanitize_metadata(cls, value: Any) -> dict[str, Any]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            return {"detail": str(value)}
        return sanitize_audit_metadata(value)
