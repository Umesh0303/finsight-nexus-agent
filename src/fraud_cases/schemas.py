"""Pydantic v2 schemas for SHERLOCK fraud investigation case management."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.schemas.tasks import normalize_customer_id


class CaseStatus(StrEnum):
    """Fraud investigation case lifecycle statuses."""

    DETECTED = "DETECTED"
    INVESTIGATING = "INVESTIGATING"
    PENDING_REVIEW = "PENDING_REVIEW"
    PENDING_CUSTOMER_VERIFICATION = "PENDING_CUSTOMER_VERIFICATION"
    CONFIRMED_FRAUD = "CONFIRMED_FRAUD"
    NOT_FRAUD = "NOT_FRAUD"
    ESCALATED = "ESCALATED"
    CLOSED = "CLOSED"


class CaseReviewDecision(StrEnum):
    """Human reviewer decisions for a fraud investigation case."""

    CONFIRM_FRAUD = "CONFIRM_FRAUD"
    MARK_NOT_FRAUD = "MARK_NOT_FRAUD"
    REQUEST_CUSTOMER_VERIFICATION = "REQUEST_CUSTOMER_VERIFICATION"
    REQUEST_FURTHER_INVESTIGATION = "REQUEST_FURTHER_INVESTIGATION"
    ESCALATE = "ESCALATE"
    CLOSE = "CLOSE"


class CustomerVerificationStatus(StrEnum):
    """Customer verification state (kept strictly separate from final fraud determination)."""

    NOT_REQUESTED = "NOT_REQUESTED"
    PENDING = "PENDING"
    CONFIRMED_LEGITIMATE = "CONFIRMED_LEGITIMATE"
    CONFIRMED_UNAUTHORIZED = "CONFIRMED_UNAUTHORIZED"
    UNREACHABLE = "UNREACHABLE"


class CustomerVerificationRecord(BaseModel):
    """Separate record tracking customer verification outreach and outcome."""

    model_config = ConfigDict(frozen=True)

    verification_id: str
    case_id: str
    customer_id: str
    status: CustomerVerificationStatus
    outcome_notes: str = ""
    recorded_by: UUID
    recorded_by_role: str
    recorded_at: datetime


class FraudCaseReviewRecord(BaseModel):
    """Immutable human reviewer decision record."""

    model_config = ConfigDict(frozen=True)

    review_id: str
    case_id: str
    reviewer_id: UUID
    reviewer_role: str
    decision: CaseReviewDecision
    decision_reason: str
    evidence_references: list[str] = Field(default_factory=list)
    idempotency_key: str | None = None
    reviewed_at: datetime


class FraudCaseAuditEntry(BaseModel):
    """Audit trail entry for a fraud investigation case."""

    model_config = ConfigDict(frozen=True)

    audit_id: str
    case_id: str
    actor_id: UUID
    actor_role: str
    action: str
    previous_status: CaseStatus | None = None
    new_status: CaseStatus
    reason: str
    evidence_references: list[str] = Field(default_factory=list)
    timestamp: datetime


class FraudInvestigationCase(BaseModel):
    """Full fraud investigation case entity."""

    model_config = ConfigDict(frozen=True)

    case_id: str
    customer_id: str
    transaction_id: str | None = None
    alert_id: str | None = None
    investigation_id: str | None = None
    status: CaseStatus = CaseStatus.DETECTED
    risk_level: str = "LOW"
    risk_score: str = "0.00"
    sherlock_summary: str = ""
    suspicious_indicators: list[dict[str, Any]] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    customer_verification_status: CustomerVerificationStatus = (
        CustomerVerificationStatus.NOT_REQUESTED
    )
    data_source: str = "synthetic_fixture"
    created_by: UUID
    created_at: datetime
    updated_at: datetime
    reviewed_at: datetime | None = None
    verification_records: list[CustomerVerificationRecord] = Field(default_factory=list)
    reviews: list[FraudCaseReviewRecord] = Field(default_factory=list)
    audit_history: list[FraudCaseAuditEntry] = Field(default_factory=list)


class FraudCaseCreateRequest(BaseModel):
    """Request payload for creating a fraud investigation case."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    customer_id: str | UUID
    transaction_id: str | None = Field(default=None, max_length=128)
    alert_id: str | None = Field(default=None, max_length=128)
    investigation_id: str | None = Field(default=None, max_length=128)
    risk_level: str = Field(default="MEDIUM", max_length=32)
    risk_score: str = Field(default="0.00", max_length=32)
    sherlock_summary: str = Field(default="", max_length=2000)
    suspicious_indicators: list[dict[str, Any]] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    data_source: str = Field(default="synthetic_fixture", max_length=64)

    @field_validator("customer_id", mode="before")
    @classmethod
    def _validate_customer_id(cls, value: object) -> str | UUID | None:
        normalized = normalize_customer_id(value)
        if normalized is None:
            raise ValueError("customer_id is required.")
        return normalized


class CustomerVerificationUpdateRequest(BaseModel):
    """Request payload for requesting or recording a customer verification outcome."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: CustomerVerificationStatus
    outcome_notes: str = Field(default="", max_length=1000)


class FraudCaseReviewRequest(BaseModel):
    """Request payload for submitting a human fraud review decision."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    decision: CaseReviewDecision
    decision_reason: str = Field(..., min_length=5, max_length=2000)
    evidence_references: list[str] = Field(default_factory=list)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
