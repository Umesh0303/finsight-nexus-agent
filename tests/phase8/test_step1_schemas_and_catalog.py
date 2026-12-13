"""Tests for Phase 8 Step 1: Core Schemas & Centralized Action Catalog."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from src.approvals.catalog import (
    ALLOWLISTED_ACTION_CATALOG,
    RESTRICTED_ACTION_DENYLIST,
    ActionType,
    ExecutionMode,
    ResourceType,
    RestrictedActionCategory,
    RiskTier,
    get_action_catalog_entry,
    get_default_approval_ttl,
    is_restricted_action,
)
from src.approvals.schemas import (
    ApprovalDecision,
    ApprovalMetadata,
    ApprovalRequest,
    ApprovalStatus,
    compute_canonical_payload_hash,
)
from src.execution.schemas import (
    ActionExecutionRequest,
    ActionProposal,
    ExecutionOutcome,
    ExecutionStatus,
    VerificationResult,
    VerificationStatus,
)
from src.identity.models import DashboardRole, DataScope
from src.schemas.tasks import AgentName

_NOW = datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC)
_LATER = _NOW + timedelta(hours=12)


def _sample_hash(
    action_type: ActionType = ActionType.FLAG_TRANSACTION_FOR_REVIEW,
    target_resource_id: str = "txn-001",
    permitted_scope: DataScope = DataScope.RISK_SCOPE,
    payload: dict[str, Any] | None = None,
) -> str:
    return compute_canonical_payload_hash(
        action_type=action_type,
        target_resource_type=ALLOWLISTED_ACTION_CATALOG[action_type].required_resource_type.value,
        target_resource_id=target_resource_id,
        permitted_scope=permitted_scope,
        payload=payload if payload is not None else {"reason": "velocity_spike"},
    )


class TestActionCatalog:
    def test_allowlisted_catalog_contains_exact_five_actions(self) -> None:
        expected = {
            ActionType.GENERATE_FINANCIAL_REPORT,
            ActionType.GENERATE_BUSINESS_REPORT,
            ActionType.FLAG_TRANSACTION_FOR_REVIEW,
            ActionType.CREATE_FRAUD_CASE,
            ActionType.ESCALATE_ACCOUNT_REVIEW,
        }
        assert set(ALLOWLISTED_ACTION_CATALOG.keys()) == expected
        assert len(ALLOWLISTED_ACTION_CATALOG) == 5

    @pytest.mark.parametrize(
        ("action_type", "expected_tier", "expected_ttl", "expected_resource"),
        [
            (
                ActionType.GENERATE_FINANCIAL_REPORT,
                RiskTier.TIER_1_LOW,
                24,
                ResourceType.FINANCIAL_REPORT,
            ),
            (
                ActionType.GENERATE_BUSINESS_REPORT,
                RiskTier.TIER_1_LOW,
                24,
                ResourceType.BUSINESS_REPORT,
            ),
            (
                ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                RiskTier.TIER_2_SENSITIVE,
                12,
                ResourceType.TRANSACTION,
            ),
            (
                ActionType.CREATE_FRAUD_CASE,
                RiskTier.TIER_2_SENSITIVE,
                12,
                ResourceType.FRAUD_CASE,
            ),
            (
                ActionType.ESCALATE_ACCOUNT_REVIEW,
                RiskTier.TIER_2_SENSITIVE,
                4,
                ResourceType.ACCOUNT,
            ),
        ],
    )
    def test_allowlisted_action_metadata_and_policies(
        self,
        action_type: ActionType,
        expected_tier: RiskTier,
        expected_ttl: int,
        expected_resource: ResourceType,
    ) -> None:
        entry = get_action_catalog_entry(action_type)
        assert entry.risk_tier == expected_tier
        assert entry.default_ttl_hours == expected_ttl
        assert get_default_approval_ttl(action_type) == timedelta(hours=expected_ttl)
        assert entry.required_resource_type == expected_resource
        assert entry.required_approval is True
        assert entry.self_approval_permitted is False
        assert entry.mock_executable is True
        assert entry.default_execution_mode == ExecutionMode.MOCK_ADAPTER
        assert DashboardRole.CUSTOMER not in entry.permitted_roles
        assert DashboardRole.UNASSIGNED not in entry.permitted_roles

    def test_role_boundaries_respected_in_catalog(self) -> None:
        biz_report = get_action_catalog_entry(ActionType.GENERATE_BUSINESS_REPORT)
        assert DashboardRole.RISK_ANALYST not in biz_report.permitted_roles
        assert DashboardRole.BUSINESS_ANALYST in biz_report.permitted_roles

        for risk_action in (
            ActionType.FLAG_TRANSACTION_FOR_REVIEW,
            ActionType.CREATE_FRAUD_CASE,
            ActionType.ESCALATE_ACCOUNT_REVIEW,
        ):
            entry = get_action_catalog_entry(risk_action)
            assert DashboardRole.BUSINESS_ANALYST not in entry.permitted_roles
            assert DashboardRole.RISK_ANALYST in entry.permitted_roles

    def test_restricted_denylist_contains_all_nine_categories(self) -> None:
        assert len(RESTRICTED_ACTION_DENYLIST) == 9
        for category in RestrictedActionCategory:
            entry = RESTRICTED_ACTION_DENYLIST[category]
            assert entry.risk_tier == RiskTier.TIER_3_RESTRICTED
            assert entry.prohibited_for_all_roles is True
            assert entry.allow_human_override is False
            assert entry.executable is False
            assert is_restricted_action(category.value) is True
            with pytest.raises(ValueError):
                ActionType(category.value)

        assert is_restricted_action("generate_financial_report") is False

    def test_global_catalog_and_denylist_are_immutable(self) -> None:
        with pytest.raises(TypeError):
            ALLOWLISTED_ACTION_CATALOG[ActionType.CREATE_FRAUD_CASE] = (  # type: ignore[index]
                ALLOWLISTED_ACTION_CATALOG[ActionType.GENERATE_FINANCIAL_REPORT]
            )
        with pytest.raises(TypeError):
            RESTRICTED_ACTION_DENYLIST[RestrictedActionCategory.MONEY_TRANSFER] = (  # type: ignore[index]
                RESTRICTED_ACTION_DENYLIST[RestrictedActionCategory.RECORD_DELETION]
            )


class TestApprovalSchemas:
    def _metadata(self) -> ApprovalMetadata:
        return ApprovalMetadata(
            correlation_id="corr-123",
            task_id=uuid4(),
            source_agent=AgentName.SHERLOCK,
            permitted_scope=DataScope.RISK_SCOPE,
            requester_role=DashboardRole.RISK_ANALYST,
            is_mock=True,
        )

    def test_valid_pending_approved_and_rejected_requests(self) -> None:
        req_id = uuid4()
        approver_id = uuid4()
        payload_hash = _sample_hash()

        pending = ApprovalRequest(
            approval_id=uuid4(),
            action_id=uuid4(),
            requester_user_id=req_id,
            action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
            risk_tier=RiskTier.TIER_2_SENSITIVE,
            status=ApprovalStatus.PENDING_APPROVAL,
            requested_at=_NOW,
            expires_at=_LATER,
            payload_hash=payload_hash,
            scope=DataScope.RISK_SCOPE,
            correlation_id="corr-123",
            metadata=self._metadata(),
        )
        assert pending.status == ApprovalStatus.PENDING_APPROVAL

        approved = ApprovalRequest(
            approval_id=uuid4(),
            action_id=uuid4(),
            requester_user_id=req_id,
            approver_user_id=approver_id,
            action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
            risk_tier=RiskTier.TIER_2_SENSITIVE,
            status=ApprovalStatus.APPROVED,
            requested_at=_NOW,
            expires_at=_LATER,
            approved_at=_NOW + timedelta(minutes=10),
            payload_hash=payload_hash,
            scope=DataScope.RISK_SCOPE,
            correlation_id="corr-123",
            metadata=self._metadata(),
        )
        assert approved.approver_user_id == approver_id

        rejected = ApprovalRequest(
            approval_id=uuid4(),
            action_id=uuid4(),
            requester_user_id=req_id,
            approver_user_id=approver_id,
            action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
            risk_tier=RiskTier.TIER_2_SENSITIVE,
            status=ApprovalStatus.REJECTED,
            requested_at=_NOW,
            expires_at=_LATER,
            rejected_at=_NOW + timedelta(minutes=10),
            rejection_reason="Insufficient corroborating evidence.",
            payload_hash=payload_hash,
            scope=DataScope.RISK_SCOPE,
            correlation_id="corr-123",
            metadata=self._metadata(),
        )
        assert rejected.status == ApprovalStatus.REJECTED

    def test_rejects_self_approval_naive_dates_invalid_uuid_and_bad_hash(self) -> None:
        same_user = uuid4()
        with pytest.raises(ValidationError):
            ApprovalRequest(
                approval_id=uuid4(),
                action_id=uuid4(),
                requester_user_id=same_user,
                approver_user_id=same_user,
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                status=ApprovalStatus.APPROVED,
                requested_at=_NOW,
                expires_at=_LATER,
                approved_at=_NOW + timedelta(minutes=5),
                payload_hash=_sample_hash(),
                scope=DataScope.RISK_SCOPE,
                correlation_id="corr-123",
                metadata=self._metadata(),
            )

        with pytest.raises(ValidationError):
            ApprovalRequest(
                approval_id=uuid4(),
                action_id=uuid4(),
                requester_user_id=uuid4(),
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                requested_at=datetime(2026, 12, 13, 10, 0, 0),
                expires_at=_LATER,
                payload_hash=_sample_hash(),
                scope=DataScope.RISK_SCOPE,
                correlation_id="corr-123",
                metadata=self._metadata(),
            )

        with pytest.raises(ValidationError):
            ApprovalRequest(
                approval_id="not-a-uuid",  # type: ignore[arg-type]
                action_id=uuid4(),
                requester_user_id=uuid4(),
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                requested_at=_NOW,
                expires_at=_LATER,
                payload_hash="badhash",
                scope=DataScope.RISK_SCOPE,
                correlation_id="corr-123",
                metadata=self._metadata(),
            )

    def test_approval_decision_validation_and_immutability(self) -> None:
        decision = ApprovalDecision(
            action_id=uuid4(),
            decision=ApprovalStatus.APPROVED,
            approver_user_id=uuid4(),
            expected_payload_hash=_sample_hash(),
            decided_at=_NOW,
            correlation_id="corr-123",
        )
        with pytest.raises(ValidationError):
            decision.decision = ApprovalStatus.REJECTED  # type: ignore[misc]

        with pytest.raises(ValidationError):
            ApprovalDecision(
                action_id=uuid4(),
                decision=ApprovalStatus.PENDING_APPROVAL,
                approver_user_id=uuid4(),
                expected_payload_hash=_sample_hash(),
                decided_at=_NOW,
                correlation_id="corr-123",
            )

        with pytest.raises(ValidationError):
            ApprovalDecision(
                action_id=uuid4(),
                decision=ApprovalStatus.REJECTED,
                approver_user_id=uuid4(),
                expected_payload_hash=_sample_hash(),
                decided_at=_NOW,
                rejection_reason=" ",
                correlation_id="corr-123",
            )


class TestExecutionSchemas:
    def test_valid_action_proposal_and_catalog_validation(self) -> None:
        params = {"severity": "high"}
        valid_hash = _sample_hash(
            ActionType.CREATE_FRAUD_CASE,
            target_resource_id="case-draft-001",
            permitted_scope=DataScope.RISK_SCOPE,
            payload=params,
        )
        proposal = ActionProposal(
            action_id=uuid4(),
            task_id=uuid4(),
            correlation_id="corr-456",
            action_type=ActionType.CREATE_FRAUD_CASE,
            risk_tier=RiskTier.TIER_2_SENSITIVE,
            description="Create fraud case for high-velocity anomaly cluster.",
            business_justification="Multiple correlated velocity and timing indicators.",
            source_agent=AgentName.SHERLOCK,
            supporting_evidence=["ev-txn-101", "ev-txn-102"],
            target_resource_type=ResourceType.FRAUD_CASE,
            target_resource_id="case-draft-001",
            permitted_scope=DataScope.RISK_SCOPE,
            proposed_parameters=params,
            requester_user_id=uuid4(),
            requester_role=DashboardRole.RISK_ANALYST,
            idempotency_key="idem-case-001",
            payload_hash=valid_hash,
            expected_outcome="Fraud case opened for analyst investigation.",
            potential_impact="Creates internal investigation ticket only.",
            verification_criteria=["case_record_created", "correlation_id_linked"],
            created_at=_NOW,
            expires_at=_LATER,
            is_mock=True,
        )
        assert proposal.is_mock is True

        # Wrong resource type for action_type
        with pytest.raises(ValidationError):
            ActionProposal(
                action_id=uuid4(),
                task_id=uuid4(),
                correlation_id="corr-456",
                action_type=ActionType.CREATE_FRAUD_CASE,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                description="Create fraud case.",
                business_justification="Correlated indicators.",
                source_agent=AgentName.SHERLOCK,
                supporting_evidence=["ev-1"],
                target_resource_type=ResourceType.ACCOUNT,
                target_resource_id="acc-1",
                permitted_scope=DataScope.RISK_SCOPE,
                requester_user_id=uuid4(),
                requester_role=DashboardRole.RISK_ANALYST,
                idempotency_key="idem-case-002",
                payload_hash=valid_hash,
                expected_outcome="Case created.",
                potential_impact="Internal ticket.",
                verification_criteria=["case_record_created"],
                created_at=_NOW,
                expires_at=_LATER,
            )

        # Invalid idempotency key with spaces
        with pytest.raises(ValidationError):
            ActionProposal(
                action_id=uuid4(),
                task_id=uuid4(),
                correlation_id="corr-456",
                action_type=ActionType.CREATE_FRAUD_CASE,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                description="Create fraud case.",
                business_justification="Correlated indicators.",
                source_agent=AgentName.SHERLOCK,
                supporting_evidence=["ev-1"],
                target_resource_type=ResourceType.FRAUD_CASE,
                target_resource_id="case-draft-001",
                permitted_scope=DataScope.RISK_SCOPE,
                proposed_parameters=params,
                requester_user_id=uuid4(),
                requester_role=DashboardRole.RISK_ANALYST,
                idempotency_key="bad key with spaces",
                payload_hash=valid_hash,
                expected_outcome="Case created.",
                potential_impact="Internal ticket.",
                verification_criteria=["case_record_created"],
                created_at=_NOW,
                expires_at=_LATER,
            )

    def test_execution_request_and_outcome_mock_provenance(self) -> None:
        esc_hash = _sample_hash(
            ActionType.ESCALATE_ACCOUNT_REVIEW,
            target_resource_id="acc-999",
            permitted_scope=DataScope.RISK_SCOPE,
            payload={},
        )
        req = ActionExecutionRequest(
            execution_id=uuid4(),
            action_id=uuid4(),
            approval_id=uuid4(),
            action_type=ActionType.ESCALATE_ACCOUNT_REVIEW,
            risk_tier=RiskTier.TIER_2_SENSITIVE,
            target_resource_type=ResourceType.ACCOUNT,
            target_resource_id="acc-999",
            requester_user_id=uuid4(),
            approver_user_id=uuid4(),
            permitted_scope=DataScope.RISK_SCOPE,
            idempotency_key="idem-esc-001",
            payload_hash=esc_hash,
            correlation_id="corr-789",
            requested_at=_NOW,
            execution_mode=ExecutionMode.MOCK_ADAPTER,
            is_mock=True,
        )
        assert req.is_mock is True
        assert req.execution_mode == ExecutionMode.MOCK_ADAPTER

        # Mock adapter mode with is_mock=False must fail
        with pytest.raises(ValidationError):
            ActionExecutionRequest(
                execution_id=uuid4(),
                action_id=uuid4(),
                approval_id=uuid4(),
                action_type=ActionType.ESCALATE_ACCOUNT_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                target_resource_type=ResourceType.ACCOUNT,
                target_resource_id="acc-999",
                requester_user_id=uuid4(),
                approver_user_id=uuid4(),
                permitted_scope=DataScope.RISK_SCOPE,
                idempotency_key="idem-esc-002",
                payload_hash=esc_hash,
                correlation_id="corr-789",
                requested_at=_NOW,
                execution_mode=ExecutionMode.MOCK_ADAPTER,
                is_mock=False,
            )

        verification = VerificationResult(
            verification_status=VerificationStatus.VERIFIED,
            checked_at=_NOW + timedelta(seconds=2),
            matched_criteria=["escalation_ticket_created"],
            is_mock=True,
        )
        outcome = ExecutionOutcome(
            execution_id=req.execution_id,
            action_id=req.action_id,
            approval_id=req.approval_id,
            action_type=req.action_type,
            status=ExecutionStatus.COMPLETED,
            verification_status=VerificationStatus.VERIFIED,
            verification_result=verification,
            idempotency_key=req.idempotency_key,
            payload_hash=req.payload_hash,
            correlation_id=req.correlation_id,
            started_at=_NOW,
            completed_at=_NOW + timedelta(seconds=2),
            is_mock=True,
            execution_mode=ExecutionMode.MOCK_ADAPTER,
        )
        assert outcome.is_mock is True
        assert outcome.execution_mode == ExecutionMode.MOCK_ADAPTER

        # Completed execution with unverified status must fail
        with pytest.raises(ValidationError):
            ExecutionOutcome(
                execution_id=req.execution_id,
                action_id=req.action_id,
                approval_id=req.approval_id,
                action_type=req.action_type,
                status=ExecutionStatus.COMPLETED,
                verification_status=VerificationStatus.FAILED,
                idempotency_key=req.idempotency_key,
                payload_hash=req.payload_hash,
                correlation_id=req.correlation_id,
                started_at=_NOW,
                completed_at=_NOW + timedelta(seconds=2),
                is_mock=True,
                execution_mode=ExecutionMode.MOCK_ADAPTER,
            )


class TestStep1RemediationHardening:
    def test_defect1_mock_only_enforced_across_all_schemas(self) -> None:
        with pytest.raises(ValidationError):
            ApprovalMetadata(
                correlation_id="corr-1",
                task_id=uuid4(),
                source_agent=AgentName.SHERLOCK,
                permitted_scope=DataScope.RISK_SCOPE,
                requester_role=DashboardRole.RISK_ANALYST,
                is_mock=False,
            )

        with pytest.raises(ValidationError):
            VerificationResult(
                verification_status=VerificationStatus.VERIFIED,
                checked_at=_NOW,
                is_mock=False,
            )

        esc_hash = _sample_hash(
            ActionType.ESCALATE_ACCOUNT_REVIEW,
            target_resource_id="acc-999",
            permitted_scope=DataScope.RISK_SCOPE,
            payload={},
        )
        with pytest.raises(ValidationError):
            ActionExecutionRequest(
                execution_id=uuid4(),
                action_id=uuid4(),
                approval_id=uuid4(),
                action_type=ActionType.ESCALATE_ACCOUNT_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                target_resource_type=ResourceType.ACCOUNT,
                target_resource_id="acc-999",
                requester_user_id=uuid4(),
                approver_user_id=uuid4(),
                permitted_scope=DataScope.RISK_SCOPE,
                idempotency_key="idem-esc-prod-01",
                payload_hash=esc_hash,
                correlation_id="corr-1",
                requested_at=_NOW,
                execution_mode=ExecutionMode.PRODUCTION_ADAPTER,
                is_mock=False,
            )

        with pytest.raises(ValidationError):
            ExecutionOutcome(
                execution_id=uuid4(),
                action_id=uuid4(),
                approval_id=uuid4(),
                action_type=ActionType.ESCALATE_ACCOUNT_REVIEW,
                status=ExecutionStatus.PENDING,
                verification_status=VerificationStatus.NOT_RUN,
                idempotency_key="idem-esc-prod-02",
                payload_hash=esc_hash,
                correlation_id="corr-1",
                started_at=_NOW,
                execution_mode=ExecutionMode.PRODUCTION_ADAPTER,
                is_mock=False,
            )

    @pytest.mark.parametrize(
        ("action_type", "agent", "role", "scope", "should_pass"),
        [
            (
                ActionType.GENERATE_FINANCIAL_REPORT,
                AgentName.FINN,
                DashboardRole.ADMIN,
                DataScope.ADMIN_SCOPE,
                True,
            ),
            (
                ActionType.GENERATE_FINANCIAL_REPORT,
                AgentName.FINN,
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
                True,
            ),
            (
                ActionType.GENERATE_FINANCIAL_REPORT,
                AgentName.FINN,
                DashboardRole.BUSINESS_ANALYST,
                DataScope.BUSINESS_SCOPE,
                True,
            ),
            (
                ActionType.GENERATE_FINANCIAL_REPORT,
                AgentName.FINN,
                DashboardRole.ADMIN,
                DataScope.RISK_SCOPE,
                False,
            ),
            (
                ActionType.GENERATE_FINANCIAL_REPORT,
                AgentName.FINN,
                DashboardRole.CUSTOMER,
                DataScope.NONE,
                False,
            ),
            (
                ActionType.GENERATE_BUSINESS_REPORT,
                AgentName.ATLAS,
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
                False,
            ),
            (
                ActionType.CREATE_FRAUD_CASE,
                AgentName.SHERLOCK,
                DashboardRole.BUSINESS_ANALYST,
                DataScope.BUSINESS_SCOPE,
                False,
            ),
            (
                ActionType.CREATE_FRAUD_CASE,
                AgentName.ATLAS,
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
                False,
            ),
        ],
    )
    def test_defect2_role_and_scope_consistency(
        self,
        action_type: ActionType,
        agent: AgentName,
        role: DashboardRole,
        scope: DataScope,
        should_pass: bool,
    ) -> None:
        entry = ALLOWLISTED_ACTION_CATALOG[action_type]
        payload = {"test": 1}
        p_hash = _sample_hash(
            action_type,
            target_resource_id="res-001",
            permitted_scope=scope,
            payload=payload,
        )
        kwargs: dict[str, Any] = {
            "action_id": uuid4(),
            "task_id": uuid4(),
            "correlation_id": "corr-role-test",
            "action_type": action_type,
            "risk_tier": entry.risk_tier,
            "description": "Role and scope consistency test proposal.",
            "business_justification": "Testing strict role-scope matrix.",
            "source_agent": agent,
            "supporting_evidence": ["ev-1"],
            "target_resource_type": entry.required_resource_type,
            "target_resource_id": "res-001",
            "permitted_scope": scope,
            "proposed_parameters": payload,
            "requester_user_id": uuid4(),
            "requester_role": role,
            "idempotency_key": "idem-role-test-01",
            "payload_hash": p_hash,
            "expected_outcome": "Validated.",
            "potential_impact": "None.",
            "verification_criteria": ["checked"],
            "created_at": _NOW,
            "expires_at": _LATER,
            "is_mock": True,
        }
        if should_pass:
            prop = ActionProposal(**kwargs)
            assert prop.requester_role == role
            assert prop.permitted_scope == scope
        else:
            with pytest.raises(ValidationError):
                ActionProposal(**kwargs)

    def test_defect3_payload_hash_integrity_and_unsupported_values(self) -> None:
        params = {"amount_threshold": "500.00", "flag": True}
        valid_hash = _sample_hash(
            ActionType.FLAG_TRANSACTION_FOR_REVIEW,
            target_resource_id="txn-100",
            permitted_scope=DataScope.RISK_SCOPE,
            payload=params,
        )

        # Mutating proposed_parameters invalidates hash
        with pytest.raises(ValidationError):
            ActionProposal(
                action_id=uuid4(),
                task_id=uuid4(),
                correlation_id="corr-hash",
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                description="Flag transaction.",
                business_justification="Anomaly detected.",
                source_agent=AgentName.SHERLOCK,
                supporting_evidence=["ev-1"],
                target_resource_type=ResourceType.TRANSACTION,
                target_resource_id="txn-100",
                permitted_scope=DataScope.RISK_SCOPE,
                proposed_parameters={"amount_threshold": "999.00", "flag": True},
                requester_user_id=uuid4(),
                requester_role=DashboardRole.RISK_ANALYST,
                idempotency_key="idem-hash-01",
                payload_hash=valid_hash,
                expected_outcome="Flagged.",
                potential_impact="Review flag only.",
                verification_criteria=["flagged"],
                created_at=_NOW,
                expires_at=_LATER,
            )

        # Mutating target_resource_id invalidates hash on ActionExecutionRequest
        with pytest.raises(ValidationError):
            ActionExecutionRequest(
                execution_id=uuid4(),
                action_id=uuid4(),
                approval_id=uuid4(),
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                target_resource_type=ResourceType.TRANSACTION,
                target_resource_id="txn-999",
                proposed_parameters=params,
                requester_user_id=uuid4(),
                approver_user_id=uuid4(),
                permitted_scope=DataScope.RISK_SCOPE,
                idempotency_key="idem-hash-02",
                payload_hash=valid_hash,
                correlation_id="corr-hash",
                requested_at=_NOW,
            )

        # Non-finite floats and unsupported types rejected
        with pytest.raises(ValueError):
            compute_canonical_payload_hash(
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                target_resource_type="transaction",
                target_resource_id="txn-100",
                permitted_scope=DataScope.RISK_SCOPE,
                payload={"score": float("nan")},
            )
        with pytest.raises(ValueError):
            compute_canonical_payload_hash(
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                target_resource_type="transaction",
                target_resource_id="txn-100",
                permitted_scope=DataScope.RISK_SCOPE,
                payload={"bad": object()},
            )

    def test_defect4_approval_lifecycle_contradictions(self) -> None:
        meta = ApprovalMetadata(
            correlation_id="corr-life",
            task_id=uuid4(),
            source_agent=AgentName.SHERLOCK,
            permitted_scope=DataScope.RISK_SCOPE,
            requester_role=DashboardRole.RISK_ANALYST,
        )
        # pending_approval with approver_user_id must fail
        with pytest.raises(ValidationError):
            ApprovalRequest(
                approval_id=uuid4(),
                action_id=uuid4(),
                requester_user_id=uuid4(),
                approver_user_id=uuid4(),
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                status=ApprovalStatus.PENDING_APPROVAL,
                requested_at=_NOW,
                expires_at=_LATER,
                payload_hash=_sample_hash(),
                scope=DataScope.RISK_SCOPE,
                correlation_id="corr-life",
                metadata=meta,
            )

        # approved_at after expires_at must fail
        with pytest.raises(ValidationError):
            ApprovalRequest(
                approval_id=uuid4(),
                action_id=uuid4(),
                requester_user_id=uuid4(),
                approver_user_id=uuid4(),
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                status=ApprovalStatus.APPROVED,
                requested_at=_NOW,
                expires_at=_LATER,
                approved_at=_LATER + timedelta(minutes=1),
                payload_hash=_sample_hash(),
                scope=DataScope.RISK_SCOPE,
                correlation_id="corr-life",
                metadata=meta,
            )

        # cancelled with rejection_reason must fail
        with pytest.raises(ValidationError):
            ApprovalRequest(
                approval_id=uuid4(),
                action_id=uuid4(),
                requester_user_id=uuid4(),
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                status=ApprovalStatus.CANCELLED,
                requested_at=_NOW,
                expires_at=_LATER,
                rejection_reason="Not allowed here",
                payload_hash=_sample_hash(),
                scope=DataScope.RISK_SCOPE,
                correlation_id="corr-life",
                metadata=meta,
            )

    def test_defect5_execution_and_verification_consistency(self) -> None:
        base = {
            "execution_id": uuid4(),
            "action_id": uuid4(),
            "approval_id": uuid4(),
            "action_type": ActionType.CREATE_FRAUD_CASE,
            "idempotency_key": "idem-exec-001",
            "payload_hash": _sample_hash(ActionType.CREATE_FRAUD_CASE),
            "correlation_id": "corr-exec",
            "started_at": _NOW,
        }
        # COMPLETED without verification_result must fail
        with pytest.raises(ValidationError):
            ExecutionOutcome(
                **base,
                status=ExecutionStatus.COMPLETED,
                verification_status=VerificationStatus.VERIFIED,
                verification_result=None,
                completed_at=_NOW + timedelta(seconds=1),
            )

        # verification_result status mismatch must fail
        with pytest.raises(ValidationError):
            ExecutionOutcome(
                **base,
                status=ExecutionStatus.VERIFICATION_REQUIRED,
                verification_status=VerificationStatus.AMBIGUOUS,
                verification_result=VerificationResult(
                    verification_status=VerificationStatus.FAILED,
                    checked_at=_NOW + timedelta(seconds=1),
                ),
            )

        # FAILED without completed_at must fail
        with pytest.raises(ValidationError):
            ExecutionOutcome(
                **base,
                status=ExecutionStatus.FAILED,
                verification_status=VerificationStatus.FAILED,
                failure_reason="Adapter timed out.",
                completed_at=None,
            )
