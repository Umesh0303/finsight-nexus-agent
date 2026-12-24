"""Domain service for SHERLOCK fraud case management & HITL review."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.fraud_cases.repository import FraudCaseRepository
from src.fraud_cases.schemas import (
    CaseReviewDecision,
    CaseStatus,
    CustomerVerificationRecord,
    CustomerVerificationStatus,
    CustomerVerificationUpdateRequest,
    FraudCaseAuditEntry,
    FraudCaseCreateRequest,
    FraudCaseReviewRecord,
    FraudCaseReviewRequest,
    FraudInvestigationCase,
)
from src.identity.models import DashboardRole, IdentityContext

_ALLOWED_CASE_ROLES = frozenset({DashboardRole.ADMIN, DashboardRole.RISK_ANALYST})

_DECISION_TO_STATUS: dict[CaseReviewDecision, CaseStatus] = {
    CaseReviewDecision.CONFIRM_FRAUD: CaseStatus.CONFIRMED_FRAUD,
    CaseReviewDecision.MARK_NOT_FRAUD: CaseStatus.NOT_FRAUD,
    CaseReviewDecision.REQUEST_CUSTOMER_VERIFICATION: CaseStatus.PENDING_CUSTOMER_VERIFICATION,
    CaseReviewDecision.REQUEST_FURTHER_INVESTIGATION: CaseStatus.INVESTIGATING,
    CaseReviewDecision.ESCALATE: CaseStatus.ESCALATED,
    CaseReviewDecision.CLOSE: CaseStatus.CLOSED,
}


class FraudCaseError(Exception):
    """Domain error with HTTP status code for fraud case operations."""

    def __init__(self, message: str, *, status_code: int, error_code: str) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code


class FraudCaseService:
    """Enforces authorization, evidence checks, idempotency, and audit history."""

    def __init__(
        self,
        *,
        repository: FraudCaseRepository,
        audit_service: AuditService | None = None,
    ) -> None:
        self._repo = repository
        self._audit = audit_service

    def _require_authorized_reviewer(
        self, identity: IdentityContext, *, customer_id: str | None = None
    ) -> None:
        if identity.account_status.strip().lower() != "active":
            raise FraudCaseError(
                "Account is not active.",
                status_code=403,
                error_code="account_inactive",
            )
        if identity.role not in _ALLOWED_CASE_ROLES:
            raise FraudCaseError(
                "Role is not authorized for fraud case management.",
                status_code=403,
                error_code="role_not_authorized_for_fraud_cases",
            )
        if (
            customer_id is not None
            and identity.role == DashboardRole.RISK_ANALYST
            and identity.customer_id is not None
            and str(identity.customer_id) != customer_id
        ):
            raise FraudCaseError(
                "Customer is outside the analyst's authorized scope.",
                status_code=403,
                error_code="cross_customer_access_denied",
            )

    async def _record_audit(
        self,
        *,
        identity: IdentityContext,
        event_type: AuditEventType,
        decision: str,
        reason_code: str,
        case_id: str,
    ) -> None:
        if self._audit is None:
            return
        await self._audit.record(
            request_id=identity.request_id,
            event_type=event_type,
            access_decision="ALLOW" if decision == "ALLOW" else "DENY",
            reason_code=reason_code,
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            requesting_agent="sherlock",
            requested_tool="fraud_case_management",
            metadata={"case_id": case_id},
        )

    async def create_case(
        self, *, body: FraudCaseCreateRequest, identity: IdentityContext
    ) -> FraudInvestigationCase:
        """Open a new fraud investigation case in PENDING_REVIEW / INVESTIGATING."""
        cust_str = str(body.customer_id)
        self._require_authorized_reviewer(identity, customer_id=cust_str)
        now = datetime.now(UTC)
        case_id = self._repo.next_case_id()
        initial_status = (
            CaseStatus.PENDING_REVIEW if body.evidence_references else CaseStatus.INVESTIGATING
        )
        audit_entry = FraudCaseAuditEntry(
            audit_id=f"aud-{uuid4().hex[:10]}",
            case_id=case_id,
            actor_id=identity.user_id,
            actor_role=identity.role.value,
            action="case_created",
            previous_status=None,
            new_status=initial_status,
            reason="Opened fraud investigation case.",
            evidence_references=list(body.evidence_references),
            timestamp=now,
        )
        case = FraudInvestigationCase(
            case_id=case_id,
            customer_id=cust_str,
            transaction_id=body.transaction_id,
            alert_id=body.alert_id,
            investigation_id=body.investigation_id,
            status=initial_status,
            risk_level=body.risk_level,
            risk_score=body.risk_score,
            sherlock_summary=body.sherlock_summary,
            suspicious_indicators=list(body.suspicious_indicators),
            evidence_references=list(body.evidence_references),
            customer_verification_status=CustomerVerificationStatus.NOT_REQUESTED,
            data_source=body.data_source,
            created_by=identity.user_id,
            created_at=now,
            updated_at=now,
            audit_history=[audit_entry],
        )
        await self._repo.save(case)
        await self._record_audit(
            identity=identity,
            event_type=AuditEventType.DATA_ACCESS_APPROVED,
            decision="ALLOW",
            reason_code="fraud_case_created",
            case_id=case_id,
        )
        return case

    async def list_cases(
        self,
        *,
        identity: IdentityContext,
        customer_id: str | None = None,
        status: CaseStatus | None = None,
    ) -> list[FraudInvestigationCase]:
        """List fraud investigation cases visible to the caller."""
        self._require_authorized_reviewer(identity, customer_id=customer_id)
        return await self._repo.list_cases(customer_id=customer_id, status=status)

    async def get_case(
        self, *, case_id: str, identity: IdentityContext
    ) -> FraudInvestigationCase:
        """Retrieve a single fraud investigation case with full audit history."""
        self._require_authorized_reviewer(identity)
        case = await self._repo.get(case_id)
        if case is None:
            raise FraudCaseError(
                f"Fraud case '{case_id}' was not found.",
                status_code=404,
                error_code="fraud_case_not_found",
            )
        self._require_authorized_reviewer(identity, customer_id=case.customer_id)
        return case

    async def record_customer_verification(
        self,
        *,
        case_id: str,
        body: CustomerVerificationUpdateRequest,
        identity: IdentityContext,
    ) -> FraudInvestigationCase:
        """Record a separate customer verification outcome (never auto-confirms fraud)."""
        case = await self.get_case(case_id=case_id, identity=identity)
        now = datetime.now(UTC)
        record = CustomerVerificationRecord(
            verification_id=f"ver-{uuid4().hex[:10]}",
            case_id=case.case_id,
            customer_id=case.customer_id,
            status=body.status,
            outcome_notes=body.outcome_notes,
            recorded_by=identity.user_id,
            recorded_by_role=identity.role.value,
            recorded_at=now,
        )
        next_status = (
            CaseStatus.PENDING_CUSTOMER_VERIFICATION
            if body.status == CustomerVerificationStatus.PENDING
            else CaseStatus.PENDING_REVIEW
        )
        audit_entry = FraudCaseAuditEntry(
            audit_id=f"aud-{uuid4().hex[:10]}",
            case_id=case.case_id,
            actor_id=identity.user_id,
            actor_role=identity.role.value,
            action="customer_verification_recorded",
            previous_status=case.status,
            new_status=next_status,
            reason=f"Customer verification status set to {body.status.value}.",
            evidence_references=[],
            timestamp=now,
        )
        updated = case.model_copy(
            update={
                "status": next_status,
                "customer_verification_status": body.status,
                "updated_at": now,
                "verification_records": [*case.verification_records, record],
                "audit_history": [*case.audit_history, audit_entry],
            }
        )
        await self._repo.save(updated)
        await self._record_audit(
            identity=identity,
            event_type=AuditEventType.DATA_ACCESS_APPROVED,
            decision="ALLOW",
            reason_code="customer_verification_recorded",
            case_id=case.case_id,
        )
        return updated

    async def submit_review(
        self,
        *,
        case_id: str,
        body: FraudCaseReviewRequest,
        identity: IdentityContext,
    ) -> FraudInvestigationCase:
        """Submit an idempotent, evidence-backed human review decision."""
        case = await self.get_case(case_id=case_id, identity=identity)

        if body.idempotency_key is not None:
            for existing in case.reviews:
                if existing.idempotency_key == body.idempotency_key:
                    if (
                        existing.reviewer_id == identity.user_id
                        and existing.decision == body.decision
                        and existing.decision_reason == body.decision_reason
                    ):
                        return case
                    raise FraudCaseError(
                        "Duplicate idempotency_key with conflicting review payload.",
                        status_code=409,
                        error_code="duplicate_review_conflict",
                    )

        combined_evidence = list(
            dict.fromkeys([*case.evidence_references, *body.evidence_references])
        )
        if body.decision == CaseReviewDecision.CONFIRM_FRAUD and not combined_evidence:
            raise FraudCaseError(
                "CONFIRM_FRAUD requires at least one supporting evidence reference; "
                "AI risk scores alone cannot confirm fraud.",
                status_code=422,
                error_code="evidence_required_to_confirm_fraud",
            )

        now = datetime.now(UTC)
        new_status = _DECISION_TO_STATUS[body.decision]
        review = FraudCaseReviewRecord(
            review_id=f"rev-{uuid4().hex[:10]}",
            case_id=case.case_id,
            reviewer_id=identity.user_id,
            reviewer_role=identity.role.value,
            decision=body.decision,
            decision_reason=body.decision_reason,
            evidence_references=list(body.evidence_references),
            idempotency_key=body.idempotency_key,
            reviewed_at=now,
        )
        audit_entry = FraudCaseAuditEntry(
            audit_id=f"aud-{uuid4().hex[:10]}",
            case_id=case.case_id,
            actor_id=identity.user_id,
            actor_role=identity.role.value,
            action=f"review_{body.decision.value.lower()}",
            previous_status=case.status,
            new_status=new_status,
            reason=body.decision_reason,
            evidence_references=list(body.evidence_references),
            timestamp=now,
        )
        updated = case.model_copy(
            update={
                "status": new_status,
                "evidence_references": combined_evidence,
                "updated_at": now,
                "reviewed_at": now,
                "reviews": [*case.reviews, review],
                "audit_history": [*case.audit_history, audit_entry],
            }
        )
        await self._repo.save(updated)
        await self._record_audit(
            identity=identity,
            event_type=AuditEventType.ACTION_APPROVED,
            decision="ALLOW",
            reason_code=f"fraud_case_{body.decision.value.lower()}",
            case_id=case.case_id,
        )
        return updated
