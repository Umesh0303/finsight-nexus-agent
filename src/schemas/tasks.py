"""Task lifecycle schemas and contracts for asynchronous agent execution (Phase 1+ foundation)."""

import json
import math
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.audit.models import AuditEvent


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
    PARTIAL = "partial"
    BLOCKED = "blocked"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


_MAX_METADATA_BYTES = 4096
_MAX_METADATA_DEPTH = 3
_MAX_METADATA_TOP_KEYS = 20
_MAX_METADATA_TOTAL_ITEMS = 50
_MAX_METADATA_KEY_LEN = 64
_MAX_METADATA_STR_LEN = 256
_CANONICAL_CUSTOMER_CODE_RE = re.compile(r"^CUST[-_]?[A-Za-z0-9]{1,64}$", re.IGNORECASE)


def normalize_customer_id(value: object) -> str | UUID | None:
    """Validate a UUID or canonical FinSight customer ID without altering its format."""
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    if not isinstance(value, str):
        raise ValueError(
            "customer_id must be a valid UUID or canonical FinSight customer ID "
            "(e.g. CUST00018630 or CUST-1001)."
        )
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("customer_id must not be empty or whitespace-only.")
    try:
        return UUID(cleaned)
    except ValueError:
        pass
    if _CANONICAL_CUSTOMER_CODE_RE.fullmatch(cleaned):
        return cleaned
    raise ValueError(
        "customer_id must be a valid UUID or canonical FinSight customer ID "
        "(e.g. CUST00018630 or CUST-1001)."
    )


def _validate_metadata_node(value: Any, *, depth: int, counter: list[int]) -> None:
    """Recursively enforce depth, item count, type, and length bounds on metadata."""
    counter[0] += 1
    if counter[0] > _MAX_METADATA_TOTAL_ITEMS:
        raise ValueError(
            f"metadata exceeds maximum of {_MAX_METADATA_TOTAL_ITEMS} total items."
        )
    if depth > _MAX_METADATA_DEPTH:
        raise ValueError(
            f"metadata exceeds maximum nesting depth of {_MAX_METADATA_DEPTH}."
        )
    if value is None or isinstance(value, bool | int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("metadata float values must be finite.")
        return
    if isinstance(value, str):
        if len(value) > _MAX_METADATA_STR_LEN:
            raise ValueError(
                f"metadata string values must not exceed {_MAX_METADATA_STR_LEN} characters."
            )
        return
    if isinstance(value, list):
        for item in value:
            _validate_metadata_node(item, depth=depth + 1, counter=counter)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str) or not k or len(k) > _MAX_METADATA_KEY_LEN:
                raise ValueError(
                    f"metadata keys must be non-empty strings of at most "
                    f"{_MAX_METADATA_KEY_LEN} characters."
                )
            _validate_metadata_node(v, depth=depth + 1, counter=counter)
        return
    raise ValueError(f"Unsupported metadata value type: {type(value).__name__}.")


class AgentTaskCreateRequest(BaseModel):
    """Request payload for submitting an asynchronous task to NEXUS.

    User identity and dashboard role are NEVER accepted from the request body;
    they are resolved server-side from the verified Supabase JWT.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str = Field(
        ...,
        min_length=3,
        max_length=4000,
        description="Natural-language request for NEXUS to analyze and plan.",
    )
    customer_id: str | UUID | None = Field(
        default=None,
        description=(
            "Optional target customer identifier (UUID or canonical FinSight customer ID "
            "such as CUST00018630 or CUST-1001); non-admin execution requires a trusted "
            "server-resolved customer scope."
        ),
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

    @field_validator("customer_id", mode="before")
    @classmethod
    def _validate_customer_id(cls, value: object) -> str | UUID | None:
        return normalize_customer_id(value)

    @field_validator("metadata")
    @classmethod
    def _validate_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > _MAX_METADATA_TOP_KEYS:
            raise ValueError(
                f"metadata must contain at most {_MAX_METADATA_TOP_KEYS} top-level keys."
            )
        counter = [0]
        _validate_metadata_node(value, depth=1, counter=counter)
        try:
            serialized = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("metadata must be JSON-serializable.") from exc
        if len(serialized.encode("utf-8")) > _MAX_METADATA_BYTES:
            raise ValueError(
                f"metadata exceeds maximum serialized size of {_MAX_METADATA_BYTES} bytes."
            )
        return value


class AgentTaskSubmissionResponse(BaseModel):
    """Immediate 202-style response contract for asynchronous task submission."""

    request_id: UUID
    status: TaskStatus
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    status_url: str
    events_url: str
    result_url: str | None = None


class AgentTaskEventsResponse(BaseModel):
    """Sanitized lifecycle and security audit events for a single agent task."""

    request_id: UUID
    status: TaskStatus
    events: list[AuditEvent] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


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
