"""Phase 8 Step 7: Independent Post-Execution Verification Engine.

Independently verifies mock adapter execution outputs against the original
approved ActionProposal, ActionExecutionRequest, canonical payload hash,
mock provenance, and expected action-specific output structure. Never modifies
the original proposal or execution outcome.
"""

import asyncio
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from src.approvals.catalog import ActionType, ExecutionMode
from src.approvals.schemas import compute_canonical_payload_hash
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.execution.adapters import MockAdapterResult
from src.execution.schemas import (
    ActionExecutionRequest,
    ActionProposal,
    VerificationResult,
    VerificationStatus,
)


class VerificationRecord(BaseModel):
    """Immutable verification evidence record."""

    model_config = ConfigDict(frozen=True)

    verification_id: UUID
    action_id: UUID
    execution_id: UUID
    idempotency_key: str
    payload_hash: str
    result: VerificationResult


class VerificationRepository(Protocol):
    """Persistence abstraction for immutable VerificationRecord entries."""

    async def save(self, record: VerificationRecord) -> None: ...

    async def get_by_execution_id(self, execution_id: UUID) -> VerificationRecord | None: ...


class InMemoryVerificationRepository:
    """Append-only in-memory verification store for Phase 8 development and tests."""

    def __init__(self) -> None:
        self._records: dict[UUID, VerificationRecord] = {}
        self._lock = asyncio.Lock()

    async def save(self, record: VerificationRecord) -> None:
        async with self._lock:
            existing = self._records.get(record.execution_id)
            if existing is not None:
                if (
                    existing.payload_hash == record.payload_hash
                    and existing.result.verification_status == record.result.verification_status
                    and existing.action_id == record.action_id
                ):
                    return
                raise ValueError(
                    f"Conflicting verification record for execution_id '{record.execution_id}'."
                )
            self._records[record.execution_id] = record

    async def get_by_execution_id(self, execution_id: UUID) -> VerificationRecord | None:
        async with self._lock:
            return self._records.get(execution_id)


class DeterministicVerificationEngine:
    """Independent post-execution verifier for Phase 8 actions."""

    def __init__(
        self,
        *,
        repository: VerificationRepository | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._repo = repository
        self._audit = audit_service

    def verify(
        self,
        *,
        proposal: ActionProposal,
        execution_request: ActionExecutionRequest,
        adapter_result: MockAdapterResult,
        checked_at: datetime | None = None,
    ) -> VerificationResult:
        """Verify adapter output independently against proposal and execution request."""
        ts = checked_at or datetime.now(UTC)
        matched: list[str] = []
        failed_checks: list[str] = []
        ambiguous_checks: list[str] = []

        # 1. Mock provenance check
        if (
            not adapter_result.is_mock
            or adapter_result.execution_mode != ExecutionMode.MOCK_ADAPTER
            or not execution_request.is_mock
            or not proposal.is_mock
        ):
            failed_checks.append("mock_provenance_mismatch")
        else:
            matched.append("mock_provenance_verified")

        # 2. Action type, resource ID, and idempotency identity
        if (
            adapter_result.action_type != proposal.action_type
            or execution_request.action_type != proposal.action_type
        ):
            failed_checks.append("action_type_mismatch")
        else:
            matched.append("action_type_verified")

        if (
            adapter_result.target_resource_id != proposal.target_resource_id
            or execution_request.target_resource_id != proposal.target_resource_id
        ):
            failed_checks.append("target_resource_mismatch")
        else:
            matched.append("target_resource_verified")

        if execution_request.idempotency_key != proposal.idempotency_key:
            failed_checks.append("idempotency_key_mismatch")
        else:
            matched.append("idempotency_key_verified")

        # 3. Canonical payload hash integrity
        expected_hash = compute_canonical_payload_hash(
            action_type=proposal.action_type,
            target_resource_type=proposal.target_resource_type.value,
            target_resource_id=proposal.target_resource_id,
            permitted_scope=proposal.permitted_scope,
            payload=proposal.proposed_parameters,
        )
        if (
            proposal.payload_hash != expected_hash
            or execution_request.payload_hash != expected_hash
        ):
            failed_checks.append("payload_hash_mismatch")
        else:
            matched.append("payload_hash_verified")

        # 4. Action-specific expected output structure
        output = adapter_result.output_data
        if not adapter_result.artifact_id or not isinstance(output, dict):
            ambiguous_checks.append("missing_adapter_artifact_or_output")
        else:
            if proposal.action_type in {
                ActionType.GENERATE_FINANCIAL_REPORT,
                ActionType.GENERATE_BUSINESS_REPORT,
            }:
                if (
                    output.get("report_id") == adapter_result.artifact_id
                    and output.get("status") == "generated"
                    and output.get("parameters") == proposal.proposed_parameters
                ):
                    matched.extend(proposal.verification_criteria)
                else:
                    ambiguous_checks.append("incomplete_report_output")
            elif proposal.action_type == ActionType.FLAG_TRANSACTION_FOR_REVIEW:
                if (
                    output.get("flag_id") == adapter_result.artifact_id
                    and output.get("transaction_id") == proposal.target_resource_id
                    and output.get("review_flagged") is True
                ):
                    matched.extend(proposal.verification_criteria)
                else:
                    ambiguous_checks.append("incomplete_transaction_flag_output")
            elif proposal.action_type == ActionType.CREATE_FRAUD_CASE:
                if (
                    output.get("case_id") == adapter_result.artifact_id
                    and output.get("case_status") == "open"
                    and output.get("correlation_id") == proposal.correlation_id
                ):
                    matched.extend(proposal.verification_criteria)
                else:
                    ambiguous_checks.append("incomplete_fraud_case_output")
            elif proposal.action_type == ActionType.ESCALATE_ACCOUNT_REVIEW:
                if (
                    output.get("escalation_id") == adapter_result.artifact_id
                    and output.get("account_id") == proposal.target_resource_id
                    and output.get("escalation_status") == "open"
                ):
                    matched.extend(proposal.verification_criteria)
                else:
                    ambiguous_checks.append("incomplete_escalation_output")

        if failed_checks:
            return VerificationResult(
                verification_status=VerificationStatus.FAILED,
                checked_at=ts,
                matched_criteria=list(dict.fromkeys(matched)),
                unmatched_criteria=failed_checks + ambiguous_checks,
                details=f"Verification failed integrity checks: {', '.join(failed_checks)}.",
                is_mock=True,
            )

        if ambiguous_checks:
            return VerificationResult(
                verification_status=VerificationStatus.AMBIGUOUS,
                checked_at=ts,
                matched_criteria=list(dict.fromkeys(matched)),
                unmatched_criteria=ambiguous_checks,
                details=(
                    "Execution integrity checks passed, but adapter output structure is "
                    f"incomplete or ambiguous: {', '.join(ambiguous_checks)}."
                ),
                is_mock=True,
            )

        return VerificationResult(
            verification_status=VerificationStatus.VERIFIED,
            checked_at=ts,
            matched_criteria=list(dict.fromkeys(matched)),
            unmatched_criteria=[],
            details="All post-execution integrity and output structure criteria verified.",
            is_mock=True,
        )

    async def verify_and_record(
        self,
        *,
        proposal: ActionProposal,
        execution_request: ActionExecutionRequest,
        adapter_result: MockAdapterResult,
        checked_at: datetime | None = None,
    ) -> VerificationResult:
        """Verify execution, persist immutable VerificationRecord, and emit audit event."""
        result = self.verify(
            proposal=proposal,
            execution_request=execution_request,
            adapter_result=adapter_result,
            checked_at=checked_at,
        )
        if self._repo is not None:
            await self._repo.save(
                VerificationRecord(
                    verification_id=uuid4(),
                    action_id=proposal.action_id,
                    execution_id=execution_request.execution_id,
                    idempotency_key=proposal.idempotency_key,
                    payload_hash=proposal.payload_hash,
                    result=result,
                )
            )
        if self._audit is not None:
            is_verified = result.verification_status == VerificationStatus.VERIFIED
            await self._audit.record(
                request_id=proposal.correlation_id,
                event_type=(
                    AuditEventType.ACTION_VERIFIED
                    if is_verified
                    else AuditEventType.ACTION_VERIFICATION_REQUIRED
                ),
                access_decision="ALLOW" if is_verified else "DENY",
                reason_code=result.verification_status.value,
                user_id=proposal.requester_user_id,
                canonical_role=proposal.requester_role.value,
                requesting_agent=proposal.source_agent.value,
                metadata={
                    "action_id": str(proposal.action_id),
                    "execution_id": str(execution_request.execution_id),
                    "is_mock": True,
                },
            )
        return result
