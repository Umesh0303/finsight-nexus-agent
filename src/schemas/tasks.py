"""Task lifecycle schemas and contracts for asynchronous agent execution (Phase 1+ foundation)."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class AgentName(StrEnum):
    """Finalized four-agent roster (no additional agents permitted)."""

    NEXUS = "nexus"
    FINN = "finn"
    SHERLOCK = "sherlock"
    ATLAS = "atlas"


class TaskStatus(StrEnum):
    """Durable lifecycle states for asynchronous agent tasks."""

    PENDING = "pending"
    QUEUED = "queued"
    PLANNING = "planning"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class AgentTaskCreateRequest(BaseModel):
    """Request payload for submitting an asynchronous task to NEXUS.

    Note: User identity and dashboard role are NEVER accepted from the request body;
    they will be resolved server-side from the verified Supabase JWT in Phase 2.
    """

    query: str = Field(
        ...,
        min_length=3,
        max_length=4000,
        description="Natural-language request for NEXUS to analyze and plan.",
    )
    customer_id: UUID | None = Field(
        default=None,
        description="Optional target customer UUID (validated server-side against role scope).",
    )
    idempotency_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Optional caller-supplied key to prevent duplicate task creation.",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional non-authoritative client context (e.g., dashboard view).",
    )


class AgentTaskSubmissionResponse(BaseModel):
    """Immediate 202-style response contract for asynchronous task submission."""

    request_id: UUID
    status: TaskStatus
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    status_url: str
    events_url: str


class AgentTaskStatusResponse(BaseModel):
    """Task status and unified result contract."""

    request_id: UUID
    status: TaskStatus
    selected_agents: list[AgentName] = Field(default_factory=list)
    result: dict[str, Any] | None = None
    limitations: list[str] = Field(default_factory=list)
    error: str | None = None
    created_at: datetime
    updated_at: datetime
