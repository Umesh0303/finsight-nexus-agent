"""Tests for Phase 8 Step 7: Independent Verification Engine."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from src.approvals.catalog import ActionType, ExecutionMode, ResourceType, RiskTier
from src.approvals.schemas import compute_canonical_payload_hash
from src.audit.service import AuditService, InMemoryAuditRepository
from src.execution.adapters import MockActionAdapter, MockAdapterResult
from src.execution.schemas import (
    ActionExecutionRequest,
    ActionProposal,
    VerificationStatus,
)
from src.execution.verifier import (
    DeterministicVerificationEngine,
    InMemoryVerificationRepository,
)
from src.identity.models import DashboardRole, DataScope
from src.schemas.tasks import AgentName

_NOW = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC)


def _proposal_and_exec_req(
    *,
    action_type: ActionType = ActionType.CREATE_FRAUD_CASE,
    risk_tier: RiskTier = RiskTier.TIER_2_SENSITIVE,
    resource_type: ResourceType = ResourceType.FRAUD_CASE,
    resource_id: str = "case-701",
    params: dict[str, Any] | None = None,
) -> tuple[ActionProposal, ActionExecutionRequest]:
    payload = params if params is not None else {
        "case_title": "Velocity anomaly",
        "severity": "high",
        "suspect_transaction_ids": ["txn-1"],
    }
    req_user = uuid4()
    approver = uuid4()
    p_hash = compute_canonical_payload_hash(
        action_type=action_type,
        target_resource_type=resource_type.value,
        target_resource_id=resource_id,
        permitted_scope=DataScope.RISK_SCOPE,
        payload=payload,
    )
    prop = ActionProposal(
        action_id=uuid4(),
        task_id=uuid4(),
        correlation_id="corr-step7-01",
        action_type=action_type,
        risk_tier=risk_tier,
        description="Test proposal.",
        business_justification="Validated evidence.",
        source_agent=AgentName.SHERLOCK,
        supporting_evidence=["ev-1"],
        target_resource_type=resource_type,
        target_resource_id=resource_id,
        permitted_scope=DataScope.RISK_SCOPE,
        proposed_parameters=payload,
        requester_user_id=req_user,
        requester_role=DashboardRole.RISK_ANALYST,
        idempotency_key="idem-step7-001",
        payload_hash=p_hash,
        expected_outcome="Done.",
        potential_impact="Mock only.",
        verification_criteria=["case_record_created"],
        created_at=_NOW,
        expires_at=_NOW + timedelta(hours=12),
        is_mock=True,
    )
    exec_req = ActionExecutionRequest(
        execution_id=uuid4(),
        action_id=prop.action_id,
        approval_id=uuid4(),
        action_type=prop.action_type,
        risk_tier=prop.risk_tier,
        target_resource_type=prop.target_resource_type,
        target_resource_id=prop.target_resource_id,
        proposed_parameters=prop.proposed_parameters,
        requester_user_id=prop.requester_user_id,
        approver_user_id=approver,
        permitted_scope=prop.permitted_scope,
        idempotency_key=prop.idempotency_key,
        payload_hash=prop.payload_hash,
        correlation_id=prop.correlation_id,
        requested_at=_NOW,
        execution_mode=ExecutionMode.MOCK_ADAPTER,
        is_mock=True,
    )
    return prop, exec_req


class TestDeterministicVerificationEngine:
    @pytest.mark.asyncio
    async def test_verified_and_recorded_for_valid_mock_execution(self) -> None:
        repo = InMemoryVerificationRepository()
        audit_repo = InMemoryAuditRepository()
        verifier = DeterministicVerificationEngine(
            repository=repo, audit_service=AuditService(repository=audit_repo)
        )
        adapter = MockActionAdapter()
        prop, exec_req = _proposal_and_exec_req()
        adapter_res = await adapter.execute(exec_req)

        result = await verifier.verify_and_record(
            proposal=prop,
            execution_request=exec_req,
            adapter_result=adapter_res,
            checked_at=_NOW + timedelta(seconds=1),
        )
        assert result.verification_status == VerificationStatus.VERIFIED
        assert result.unmatched_criteria == []
        assert result.is_mock is True

        stored = await repo.get_by_execution_id(exec_req.execution_id)
        assert stored is not None
        assert stored.payload_hash == prop.payload_hash

    def test_detects_missing_output_and_integrity_mismatches(self) -> None:
        verifier = DeterministicVerificationEngine()
        prop, exec_req = _proposal_and_exec_req()

        # Missing / incomplete adapter output -> AMBIGUOUS (never VERIFIED)
        incomplete = MockAdapterResult(
            adapter_name="mock_action_adapter",
            action_type=prop.action_type,
            target_resource_id=prop.target_resource_id,
            artifact_id="mock-case-1",
            output_data={"case_id": "mock-case-1", "case_status": "unknown"},
            is_mock=True,
            execution_mode=ExecutionMode.MOCK_ADAPTER,
        )
        res_ambig = verifier.verify(
            proposal=prop, execution_request=exec_req, adapter_result=incomplete, checked_at=_NOW
        )
        assert res_ambig.verification_status == VerificationStatus.AMBIGUOUS
        assert "incomplete_fraud_case_output" in res_ambig.unmatched_criteria

        # Resource mismatch -> FAILED
        wrong_res = incomplete.model_copy(update={"target_resource_id": "case-wrong"})
        res_fail = verifier.verify(
            proposal=prop, execution_request=exec_req, adapter_result=wrong_res, checked_at=_NOW
        )
        assert res_fail.verification_status == VerificationStatus.FAILED
        assert "target_resource_mismatch" in res_fail.unmatched_criteria

        # Non-mock adapter result -> FAILED
        non_mock = incomplete.model_copy(update={"is_mock": False})
        res_mock_fail = verifier.verify(
            proposal=prop, execution_request=exec_req, adapter_result=non_mock, checked_at=_NOW
        )
        assert res_mock_fail.verification_status == VerificationStatus.FAILED
        assert "mock_provenance_mismatch" in res_mock_fail.unmatched_criteria
