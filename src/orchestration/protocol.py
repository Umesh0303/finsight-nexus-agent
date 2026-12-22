"""Controlled multi-agent communication envelopes and context-sharing filter."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.identity.models import DataScope, IdentityContext
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName

_FORBIDDEN_CONTEXT_KEYS = frozenset(
    {
        "jwt",
        "token",
        "authorization",
        "password",
        "secret",
        "raw_records",
        "customer_pii",
        "customer_id",
        "account_id",
        "email",
        "phone",
        "phone_number",
        "ssn",
        "account_number",
        "permissions",
        "role_override",
    }
)


class AgentRequestEnvelope(BaseModel):
    """Validated request envelope dispatched exclusively from NEXUS to a sub-agent."""

    model_config = ConfigDict(frozen=True)

    request_id: UUID
    task_id: UUID
    correlation_id: str = Field(..., min_length=1, max_length=128)
    source_agent: Literal[AgentName.NEXUS] = AgentName.NEXUS
    target_agent: Literal[AgentName.FINN, AgentName.SHERLOCK, AgentName.ATLAS]
    identity: IdentityContext = Field(..., exclude=True)
    execution_context: AgentExecutionContext
    intent: str = Field(..., min_length=1, max_length=200)
    analysis_period_label: str = "last_30_days"
    permitted_scope: DataScope
    approved_context_refs: dict[str, Any] = Field(default_factory=dict)
    deadline_utc: datetime | None = None

    @model_validator(mode="after")
    def _validate_security_invariants(self) -> "AgentRequestEnvelope":
        if self.execution_context.agent != self.target_agent:
            raise ValueError("execution_context.agent must match target_agent.")
        if self.execution_context.effective_scope != self.permitted_scope:
            raise ValueError("execution_context.effective_scope must match permitted_scope.")
        if self.permitted_scope != self.identity.authorized_scope:
            raise ValueError("permitted_scope must match identity.authorized_scope.")
        if self.permitted_scope == DataScope.NONE:
            raise ValueError("permitted_scope cannot be NONE for sub-agent dispatch.")
        return self


class AgentResponseEnvelope(BaseModel):
    """Validated common response envelope returned by sub-agents to NEXUS."""

    model_config = ConfigDict(frozen=True)

    request_id: UUID
    task_id: UUID
    correlation_id: str = Field(..., min_length=1, max_length=128)
    agent_name: AgentName
    execution_status: Literal[
        "success", "skipped", "blocked", "partial", "failed", "timeout", "cancelled"
    ]
    findings: list[str] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    evidence_references: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    data_source: str = "synthetic_fixture"
    is_mock: bool = True
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    error: str | None = None
    period_label: str | None = None
    currency: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


def sanitize_shared_context(raw_context: dict[str, Any]) -> dict[str, Any]:
    """Filter inter-agent context to minimal, PII-free, non-privileged fields."""
    cleaned: dict[str, Any] = {}
    for key, value in raw_context.items():
        lowered = key.lower()
        if lowered in _FORBIDDEN_CONTEXT_KEYS or any(
            bad in lowered for bad in ("token", "secret", "password", "pii", "sql")
        ):
            continue
        if isinstance(value, dict):
            cleaned[key] = sanitize_shared_context(value)
        elif isinstance(value, list):
            cleaned[key] = [
                sanitize_shared_context(item) if isinstance(item, dict) else item
                for item in value[:20]
            ]
        else:
            cleaned[key] = value
    return cleaned
