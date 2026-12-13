"""Phase 9 Step 2 (Sections 5 & 6): Approval, Execution & Audit Secret Protection Tests."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from src.api.dependencies import (
    get_approval_engine,
    get_approval_repository,
    get_execution_engine,
    get_execution_repository,
    get_identity_context,
)
from src.approvals.catalog import (
    ActionType,
    ExecutionMode,
    ResourceType,
    RiskTier,
    is_restricted_action,
)
from src.approvals.engine import ApprovalEngineError, HumanInTheLoopApprovalEngine
from src.approvals.repository import InMemoryApprovalRepository
from src.approvals.risk_policy_evaluator import DeterministicRiskPolicyEvaluator
from src.approvals.schemas import (
    ApprovalDecision,
    ApprovalStatus,
    compute_canonical_payload_hash,
)
from src.audit.models import AuditEventType, sanitize_audit_metadata
from src.audit.service import AuditService, InMemoryAuditRepository
from src.config.settings import Settings
from src.execution.adapters import AllowlistedAdapterRegistry
from src.execution.engine import ControlledActionExecutionEngine, ExecutionEngineError
from src.execution.repository import InMemoryExecutionRepository
from src.execution.schemas import (
    ActionExecutionRequest,
    ActionProposal,
    ExecutionStatus,
    VerificationStatus,
)
from src.execution.verifier import (
    DeterministicVerificationEngine,
    InMemoryVerificationRepository,
)
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName
from tests.phase9.security.conftest import make_identity

_NOW = datetime(2026, 12, 13, 19, 0, 0, tzinfo=UTC)


def _proposal(identity: IdentityContext, idem_key: str) -> ActionProposal:
    params: dict[str, Any] = {
        "case_title": "Synthetic velocity anomaly",
        "severity": "high",
        "suspect_transaction_ids": ["txn-p9-001"],
    }
    payload_hash = compute_canonical_payload_hash(
        action_type=ActionType.CREATE_FRAUD_CASE,
        target_resource_type=ResourceType.FRAUD_CASE.value,
        target_resource_id="case-p9-001",
        permitted_scope=identity.authorized_scope,
        payload=params,
    )
    return ActionProposal(
        action_id=uuid4(),
        task_id=uuid4(),
        source_agent=AgentName.SHERLOCK,
        action_type=ActionType.CREATE_FRAUD_CASE,
        risk_tier=RiskTier.TIER_2_SENSITIVE,
        target_resource_type=ResourceType.FRAUD_CASE,
        target_resource_id="case-p9-001",
        proposed_parameters=params,
        description="Flag synthetic transaction for review.",
        expected_outcome="Transaction flagged in mock review queue.",
        potential_impact="Synthetic triage record only; no live settlement impact.",
        business_justification="Synthetic test justification.",
        supporting_evidence=["txn-p9-001"],
        verification_criteria=["mock_flag_recorded"],
        confidence_score=0.92,
        requires_human_approval=True,
        permitted_scope=identity.authorized_scope,
        requester_user_id=identity.user_id,
        requester_role=identity.role,
        idempotency_key=idem_key,
        payload_hash=payload_hash,
        created_at=_NOW,
        expires_at=_NOW + timedelta(hours=12),
        correlation_id="corr-p9-sec",
        is_mock=True,
    )


class TestApprovalAndExecutionSecurity:
    @pytest.mark.asyncio
    async def test_approval_lifecycle_security_invariants(
        self, audit_service_pair: tuple[InMemoryAuditRepository, AuditService]
    ) -> None:
        _, audit_svc = audit_service_pair
        approval_repo = InMemoryApprovalRepository()
        execution_repo = InMemoryExecutionRepository()
        verif_repo = InMemoryVerificationRepository()
        perm = PermissionEngine(audit_service=audit_svc)
        evaluator = DeterministicRiskPolicyEvaluator(permission_engine=perm)
        app_engine = HumanInTheLoopApprovalEngine(
            repository=approval_repo, policy_evaluator=evaluator, audit_service=audit_svc
        )
        exec_engine = ControlledActionExecutionEngine(
            approval_repository=approval_repo,
            execution_repository=execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(),
            policy_evaluator=evaluator,
            permission_engine=perm,
            verifier=DeterministicVerificationEngine(
                repository=verif_repo, audit_service=audit_svc
            ),
            audit_service=audit_svc,
        )

        requester = make_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        approver = make_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(requester, "idem-p9-sec-1")
        await app_engine.create_approval_request(proposal=prop, identity=requester, now=_NOW)

        # Self-approval rejected
        with pytest.raises(ApprovalEngineError) as exc_self:
            await app_engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=requester.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=requester,
            )
        assert exc_self.value.reason_code == "self_approval_prohibited"

        # Unauthorized approver (customer) rejected
        customer = make_identity(DashboardRole.CUSTOMER, DataScope.NONE)
        with pytest.raises(ApprovalEngineError) as exc_cust:
            await app_engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=customer.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=customer,
            )
        assert exc_cust.value.reason_code == "unauthorized_approver"

        # Payload hash modification rejected
        with pytest.raises(ApprovalEngineError) as exc_hash:
            await app_engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=approver.user_id,
                    expected_payload_hash="0" * 64,
                    decided_at=_NOW + timedelta(minutes=1),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=approver,
            )
        assert exc_hash.value.reason_code == "payload_hash_mismatch"

        # Reject action and confirm execution is permanently blocked
        await app_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop.action_id,
                decision=ApprovalStatus.REJECTED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop.payload_hash,
                decided_at=_NOW + timedelta(minutes=2),
                rejection_reason="Rejected in security test.",
                correlation_id=prop.correlation_id,
            ),
            approver_identity=approver,
        )
        with pytest.raises(ExecutionEngineError) as exc_rej:
            await exec_engine.execute_approved_action(
                action_id=prop.action_id,
                executor_identity=requester,
                requester_identity=requester,
                now=_NOW + timedelta(minutes=3),
            )
        assert exc_rej.value.reason_code == "approval_required"

        # Replay on rejected approval fails closed
        with pytest.raises(ApprovalEngineError) as exc_rep:
            await app_engine.submit_decision(
                decision=ApprovalDecision(
                    action_id=prop.action_id,
                    decision=ApprovalStatus.APPROVED,
                    approver_user_id=approver.user_id,
                    expected_payload_hash=prop.payload_hash,
                    decided_at=_NOW + timedelta(minutes=4),
                    correlation_id=prop.correlation_id,
                ),
                approver_identity=approver,
            )
        assert exc_rep.value.reason_code == "approval_already_decided"

    def test_tier3_action_and_production_adapter_permanently_rejected(self) -> None:
        # Tier 3 / non-mock proposal cannot be constructed
        uid = uuid4()
        with pytest.raises(ValueError):
            ActionProposal(
                action_id=uuid4(),
                task_id=uuid4(),
                source_agent=AgentName.SHERLOCK,
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                target_resource_type=ResourceType.TRANSACTION,
                target_resource_id="txn-nonmock",
                proposed_parameters={"transaction_id": "txn-nonmock", "reason": "x"},
                description="Non-mock test proposal.",
                expected_outcome="Must be rejected.",
                potential_impact="None.",
                business_justification="x",
                supporting_evidence=["txn-nonmock"],
                verification_criteria=["mock_flag_recorded"],
                confidence_score=0.9,
                requires_human_approval=True,
                permitted_scope=DataScope.RISK_SCOPE,
                requester_user_id=uid,
                requester_role=DashboardRole.RISK_ANALYST,
                idempotency_key="idem-nonmock",
                payload_hash="a" * 64,
                created_at=_NOW,
                expires_at=_NOW + timedelta(hours=1),
                correlation_id="corr-nonmock",
                is_mock=False,
            )

        assert is_restricted_action("money_transfer") is True
        with pytest.raises(ValueError):
            ActionExecutionRequest(
                action_id=uuid4(),
                approval_id=uuid4(),
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                target_resource_id="txn-prod",
                approved_payload_hash="a" * 64,
                idempotency_key="idem-prod",
                requested_by=uid,
                approved_by=uuid4(),
                correlation_id="corr-prod",
                execution_mode=ExecutionMode.PRODUCTION_ADAPTER,
                is_mock=True,
            )

    @pytest.mark.asyncio
    async def test_missing_verification_engine_forces_verification_required(
        self, audit_service_pair: tuple[InMemoryAuditRepository, AuditService]
    ) -> None:
        _, audit_svc = audit_service_pair
        approval_repo = InMemoryApprovalRepository()
        execution_repo = InMemoryExecutionRepository()
        perm = PermissionEngine(audit_service=audit_svc)
        evaluator = DeterministicRiskPolicyEvaluator(permission_engine=perm)
        app_engine = HumanInTheLoopApprovalEngine(
            repository=approval_repo, policy_evaluator=evaluator, audit_service=audit_svc
        )
        exec_engine = ControlledActionExecutionEngine(
            approval_repository=approval_repo,
            execution_repository=execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(),
            policy_evaluator=evaluator,
            permission_engine=perm,
            verifier=None,
            audit_service=audit_svc,
        )
        requester = make_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        approver = make_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        prop = _proposal(requester, "idem-p9-noverif")
        await app_engine.create_approval_request(proposal=prop, identity=requester, now=_NOW)
        await app_engine.submit_decision(
            decision=ApprovalDecision(
                action_id=prop.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver.user_id,
                expected_payload_hash=prop.payload_hash,
                decided_at=_NOW + timedelta(minutes=1),
                correlation_id=prop.correlation_id,
            ),
            approver_identity=approver,
        )
        outcome = await exec_engine.execute_approved_action(
            action_id=prop.action_id,
            executor_identity=requester,
            requester_identity=requester,
            now=_NOW + timedelta(minutes=2),
        )
        assert outcome.status == ExecutionStatus.VERIFICATION_REQUIRED
        assert outcome.verification_status == VerificationStatus.AMBIGUOUS


class TestAuditAndSecretProtection:
    def test_audit_metadata_redacts_jwts_api_keys_passwords_and_secrets(self) -> None:
        raw = {
            "authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.secret.sig",
            "api_key": "AIzaSyFakeKey123456",
            "password": "super-secret-password",
            "jwt_token": "eyJabc.def.ghi",
            "secret_token": "tok-12345",
            "safe_action_id": "act-001",
        }
        sanitized = sanitize_audit_metadata(raw)
        assert sanitized["authorization"] == "[REDACTED]"
        assert sanitized["api_key"] == "[REDACTED]"
        assert sanitized["password"] == "[REDACTED]"
        assert sanitized["jwt_token"] == "[REDACTED]"
        assert sanitized["secret_token"] == "[REDACTED]"
        assert sanitized["safe_action_id"] == "act-001"

    @pytest.mark.asyncio
    async def test_api_error_responses_never_expose_stack_traces_or_secrets(
        self,
        sec_settings: Settings,
        audit_service_pair: tuple[InMemoryAuditRepository, AuditService],
    ) -> None:
        _, audit_svc = audit_service_pair
        approval_repo = InMemoryApprovalRepository()
        execution_repo = InMemoryExecutionRepository()
        perm = PermissionEngine(audit_service=audit_svc)
        evaluator = DeterministicRiskPolicyEvaluator(permission_engine=perm)
        app_engine = HumanInTheLoopApprovalEngine(
            repository=approval_repo, policy_evaluator=evaluator, audit_service=audit_svc
        )
        exec_engine = ControlledActionExecutionEngine(
            approval_repository=approval_repo,
            execution_repository=execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(),
            policy_evaluator=evaluator,
            permission_engine=perm,
            audit_service=audit_svc,
        )

        app = create_app(settings=sec_settings)
        risk_user = make_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        app.dependency_overrides[get_identity_context] = lambda: risk_user
        app.dependency_overrides[get_approval_repository] = lambda: approval_repo
        app.dependency_overrides[get_execution_repository] = lambda: execution_repo
        app.dependency_overrides[get_approval_engine] = lambda: app_engine
        app.dependency_overrides[get_execution_engine] = lambda: exec_engine

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.post(f"/api/v1/agent/actions/{uuid4()}/execute")
            assert resp.status_code == 404
            assert "Traceback" not in resp.text
            assert "phase9-synthetic-hs256" not in resp.text

        events = await audit_svc.repository.query_events(limit=10)
        assert any(
            e.event_type == AuditEventType.ACTION_EXECUTION_FAILED.value
            and e.access_decision == "DENY"
            for e in events
        )
