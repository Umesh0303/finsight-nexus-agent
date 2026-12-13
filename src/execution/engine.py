"""Phase 8 Step 6: Controlled Action Execution Engine.

Executes only approved, unexpired, policy-verified, mock-only ActionProposals
via allowlisted adapters, with per-action locking, idempotency, pre-execution
revalidation, and immutable audit logging.
"""

import contextlib
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from src.api.exceptions import AuthorizationError
from src.approvals.catalog import ALLOWLISTED_ACTION_CATALOG, ExecutionMode, is_restricted_action
from src.approvals.engine import BoundedActionLockRegistry
from src.approvals.repository import ApprovalRepository
from src.approvals.risk_policy_evaluator import (
    DeterministicRiskPolicyEvaluator,
    PolicyEvaluationRequest,
)
from src.approvals.schemas import ApprovalStatus, compute_canonical_payload_hash
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.execution.adapters import AllowlistedAdapterRegistry, MockAdapterResult
from src.execution.repository import ExecutionRepository
from src.execution.schemas import (
    ActionExecutionRequest,
    ActionProposal,
    ExecutionOutcome,
    ExecutionStatus,
    VerificationResult,
    VerificationStatus,
)
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine


class PostExecutionVerifier(Protocol):
    """Protocol for Step 7 independent post-execution verification."""

    async def verify_and_record(
        self,
        *,
        proposal: ActionProposal,
        execution_request: ActionExecutionRequest,
        adapter_result: MockAdapterResult,
        checked_at: datetime | None = None,
    ) -> VerificationResult: ...


class ExecutionEngineError(ValueError):
    """Structured error raised by ControlledActionExecutionEngine."""

    def __init__(self, message: str, *, reason_code: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.status_code = status_code


class ControlledActionExecutionEngine:
    """Executes approved allowlisted actions safely with pre-execution revalidation."""

    def __init__(
        self,
        *,
        approval_repository: ApprovalRepository,
        execution_repository: ExecutionRepository,
        adapter_registry: AllowlistedAdapterRegistry,
        policy_evaluator: DeterministicRiskPolicyEvaluator,
        permission_engine: PermissionEngine,
        audit_service: AuditService,
        verifier: PostExecutionVerifier | None = None,
    ) -> None:
        self._approval_repo = approval_repository
        self._execution_repo = execution_repository
        self._adapters = adapter_registry
        self._policy_evaluator = policy_evaluator
        self._permission_engine = permission_engine
        self._audit = audit_service
        self._verifier = verifier
        self._lock_registry = BoundedActionLockRegistry()

    @property
    def active_lock_count(self) -> int:
        """Return count of currently active per-action locks."""
        return self._lock_registry.active_lock_count

    async def _record_denial_audit(
        self,
        *,
        actor_identity: IdentityContext,
        action_id: UUID,
        reason_code: str,
        task_id: UUID | None = None,
        action_type: str | None = None,
        source_agent: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        """Record a security denial audit event without masking the denial on audit failure."""
        meta: dict[str, object] = {"action_id": str(action_id)}
        if task_id is not None:
            meta["task_id"] = str(task_id)
        if action_type is not None:
            meta["action_type"] = action_type
        if correlation_id is not None:
            meta["correlation_id"] = correlation_id
        with contextlib.suppress(Exception):
            await self._audit.record(
                request_id=actor_identity.request_id,
                event_type=AuditEventType.ACTION_EXECUTION_FAILED,
                access_decision="DENY",
                reason_code=reason_code,
                user_id=actor_identity.user_id,
                canonical_role=actor_identity.role.value,
                requesting_agent=source_agent,
                metadata=meta,
            )

    async def execute_approved_action(
        self,
        *,
        action_id: UUID,
        executor_identity: IdentityContext,
        requester_identity: IdentityContext | None = None,
        now: datetime | None = None,
    ) -> ExecutionOutcome:
        """Execute an approved, unexpired proposal via allowlisted mock adapters."""
        exec_time = now or datetime.now(UTC)
        if (
            executor_identity.account_status != "active"
            or executor_identity.role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
            or executor_identity.authorized_scope == DataScope.NONE
        ):
            await self._record_denial_audit(
                actor_identity=executor_identity,
                action_id=action_id,
                reason_code="unauthorized_executor",
            )
            raise ExecutionEngineError(
                f"Role '{executor_identity.role.value}' is not authorized to execute actions.",
                reason_code="unauthorized_executor",
                status_code=403,
            )

        if requester_identity is None:
            await self._record_denial_audit(
                actor_identity=executor_identity,
                action_id=action_id,
                reason_code="missing_requester_identity",
            )
            raise ExecutionEngineError(
                "Trusted requester_identity is required for execution.",
                reason_code="missing_requester_identity",
                status_code=403,
            )

        if (
            requester_identity.account_status != "active"
            or requester_identity.role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
            or requester_identity.authorized_scope == DataScope.NONE
        ):
            await self._record_denial_audit(
                actor_identity=requester_identity,
                action_id=action_id,
                reason_code="inactive_requester",
            )
            raise ExecutionEngineError(
                "Requester identity is inactive or unauthorized for execution.",
                reason_code="inactive_requester",
                status_code=403,
            )

        async with self._lock_registry.acquire(action_id):
            # 1. Idempotency check (prevent duplicate side effects)
            prior = await self._execution_repo.get_by_action_id(action_id)
            if prior is not None:
                return prior

            record = await self._approval_repo.get_by_action_id(action_id)
            if record is None:
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=action_id,
                    reason_code="action_not_found",
                )
                raise ExecutionEngineError(
                    f"Action '{action_id}' not found.",
                    reason_code="action_not_found",
                    status_code=404,
                )
            proposal, approval_req = record

            prior_by_key = await self._execution_repo.get_by_idempotency_key(
                proposal.idempotency_key
            )
            if prior_by_key is not None:
                if prior_by_key.payload_hash != proposal.payload_hash:
                    await self._record_denial_audit(
                        actor_identity=executor_identity,
                        action_id=proposal.action_id,
                        task_id=proposal.task_id,
                        action_type=proposal.action_type.value,
                        source_agent=proposal.source_agent.value,
                        correlation_id=proposal.correlation_id,
                        reason_code="idempotency_conflict",
                    )
                    raise ExecutionEngineError(
                        "Idempotency key conflicts with an existing execution.",
                        reason_code="idempotency_conflict",
                        status_code=409,
                    )
                return prior_by_key

            # 2. Must be APPROVED and unexpired
            if approval_req.status != ApprovalStatus.APPROVED:
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="approval_required",
                )
                raise ExecutionEngineError(
                    f"Action cannot execute in approval status '{approval_req.status.value}'.",
                    reason_code="approval_required",
                    status_code=409,
                )
            if exec_time >= approval_req.expires_at or exec_time >= proposal.expires_at:
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="approval_expired",
                )
                raise ExecutionEngineError(
                    "Approval or proposal has expired and cannot be executed.",
                    reason_code="approval_expired",
                    status_code=410,
                )

            # 3. Tier 3 & mock-only enforcement
            if is_restricted_action(proposal.action_type.value):
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="restricted_action_prohibited",
                )
                raise ExecutionEngineError(
                    "Restricted Tier 3 actions cannot be executed.",
                    reason_code="restricted_action_prohibited",
                    status_code=403,
                )
            if proposal.action_type not in ALLOWLISTED_ACTION_CATALOG:
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="unsupported_action_type",
                )
                raise ExecutionEngineError(
                    f"Action '{proposal.action_type}' is not allowlisted.",
                    reason_code="unsupported_action_type",
                    status_code=403,
                )
            if not proposal.is_mock:
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="non_mock_execution_prohibited",
                )
                raise ExecutionEngineError(
                    "Phase 8 only permits mock execution (is_mock=True).",
                    reason_code="non_mock_execution_prohibited",
                    status_code=403,
                )

            # 4. Revalidate payload hash & approval binding
            computed_hash = compute_canonical_payload_hash(
                action_type=proposal.action_type,
                target_resource_type=proposal.target_resource_type.value,
                target_resource_id=proposal.target_resource_id,
                permitted_scope=proposal.permitted_scope,
                payload=proposal.proposed_parameters,
            )
            if (
                computed_hash != proposal.payload_hash
                or approval_req.payload_hash != proposal.payload_hash
            ):
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="payload_hash_mismatch",
                )
                raise ExecutionEngineError(
                    "Payload hash mismatch between proposal and approval.",
                    reason_code="payload_hash_mismatch",
                    status_code=409,
                )

            # 5. Separation of duties & live requester/executor authorization revalidation
            if (
                approval_req.approver_user_id is None
                or approval_req.approver_user_id == approval_req.requester_user_id
            ):
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="self_approval_prohibited",
                )
                raise ExecutionEngineError(
                    "Approval violates separation-of-duties policy.",
                    reason_code="self_approval_prohibited",
                    status_code=403,
                )

            if requester_identity.user_id != proposal.requester_user_id:
                await self._record_denial_audit(
                    actor_identity=requester_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="requester_identity_mismatch",
                )
                raise ExecutionEngineError(
                    "Authenticated requester identity does not match proposal requester_user_id.",
                    reason_code="requester_identity_mismatch",
                    status_code=403,
                )

            if requester_identity.role != proposal.requester_role:
                await self._record_denial_audit(
                    actor_identity=requester_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="requester_role_mismatch",
                )
                raise ExecutionEngineError(
                    "Requester role has changed and no longer matches proposal requester_role.",
                    reason_code="requester_role_mismatch",
                    status_code=403,
                )

            if (
                ROLE_TO_SCOPE[requester_identity.role] != requester_identity.authorized_scope
                or requester_identity.authorized_scope != proposal.permitted_scope
            ):
                await self._record_denial_audit(
                    actor_identity=requester_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="requester_scope_mismatch",
                )
                raise ExecutionEngineError(
                    "Requester scope does not match proposal permitted_scope.",
                    reason_code="requester_scope_mismatch",
                    status_code=403,
                )

            if (
                executor_identity.role != DashboardRole.ADMIN
                and executor_identity.authorized_scope != proposal.permitted_scope
            ):
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="executor_scope_mismatch",
                )
                raise ExecutionEngineError(
                    "Executor scope does not match proposal permitted_scope.",
                    reason_code="executor_scope_mismatch",
                    status_code=403,
                )

            policy_recheck = self._policy_evaluator.evaluate(
                PolicyEvaluationRequest(
                    proposal=proposal,
                    identity=requester_identity,
                    evaluated_at=exec_time,
                    proposed_approver_id=approval_req.approver_user_id,
                    proposed_approver_role=approval_req.metadata.approver_role,
                )
            )
            if not policy_recheck.policy_allowed:
                reason = (
                    policy_recheck.rejection_reasons[0].code
                    if policy_recheck.rejection_reasons
                    else "policy_revalidation_failed"
                )
                await self._record_denial_audit(
                    actor_identity=requester_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code=reason,
                )
                raise ExecutionEngineError(
                    "Pre-execution policy revalidation failed.",
                    reason_code=reason,
                    status_code=403,
                )

            try:
                await self._permission_engine.authorize_agent(
                    identity=requester_identity,
                    agent=proposal.source_agent,
                    issued_by="nexus_orchestrator",
                )
                await self._permission_engine.authorize_agent(
                    identity=executor_identity,
                    agent=proposal.source_agent,
                    issued_by="nexus_orchestrator",
                )
            except AuthorizationError as exc:
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="permission_engine_denied",
                )
                raise ExecutionEngineError(
                    "Phase 2 PermissionEngine denied execution.",
                    reason_code="permission_engine_denied",
                    status_code=403,
                ) from exc

            # 6. Build validated ActionExecutionRequest & execute allowlisted mock adapter
            exec_req = ActionExecutionRequest(
                execution_id=uuid4(),
                action_id=proposal.action_id,
                approval_id=approval_req.approval_id,
                action_type=proposal.action_type,
                risk_tier=proposal.risk_tier,
                target_resource_type=proposal.target_resource_type,
                target_resource_id=proposal.target_resource_id,
                proposed_parameters=proposal.proposed_parameters,
                requester_user_id=proposal.requester_user_id,
                approver_user_id=approval_req.approver_user_id,
                permitted_scope=proposal.permitted_scope,
                idempotency_key=proposal.idempotency_key,
                payload_hash=proposal.payload_hash,
                correlation_id=proposal.correlation_id,
                requested_at=exec_time,
                execution_mode=ExecutionMode.MOCK_ADAPTER,
                is_mock=True,
            )

            await self._audit.record(
                request_id=executor_identity.request_id,
                event_type=AuditEventType.ACTION_EXECUTION_STARTED,
                access_decision="INFO",
                reason_code="execution_started",
                user_id=executor_identity.user_id,
                canonical_role=executor_identity.role.value,
                requesting_agent=proposal.source_agent.value,
                metadata={
                    "action_id": str(proposal.action_id),
                    "execution_id": str(exec_req.execution_id),
                    "execution_mode": ExecutionMode.MOCK_ADAPTER.value,
                    "is_mock": True,
                },
            )

            try:
                adapter = self._adapters.get_adapter(proposal.action_type)
                adapter_result = await adapter.execute(exec_req)
            except Exception as exc:
                finished_at = now or datetime.now(UTC)
                failed_outcome = ExecutionOutcome(
                    execution_id=exec_req.execution_id,
                    action_id=proposal.action_id,
                    approval_id=approval_req.approval_id,
                    action_type=proposal.action_type,
                    status=ExecutionStatus.FAILED,
                    verification_status=VerificationStatus.FAILED,
                    verification_result=None,
                    idempotency_key=proposal.idempotency_key,
                    payload_hash=proposal.payload_hash,
                    correlation_id=proposal.correlation_id,
                    started_at=exec_time,
                    completed_at=finished_at,
                    failure_reason=f"Adapter execution failed: {exc}",
                    execution_metadata={"execution_mode": ExecutionMode.MOCK_ADAPTER.value},
                    is_mock=True,
                    execution_mode=ExecutionMode.MOCK_ADAPTER,
                )
                await self._execution_repo.save(failed_outcome)
                await self._audit.record(
                    request_id=executor_identity.request_id,
                    event_type=AuditEventType.ACTION_EXECUTION_FAILED,
                    access_decision="DENY",
                    reason_code="adapter_execution_failed",
                    user_id=executor_identity.user_id,
                    canonical_role=executor_identity.role.value,
                    requesting_agent=proposal.source_agent.value,
                    metadata={"action_id": str(proposal.action_id)},
                )
                return failed_outcome

            finished_at = now or datetime.now(UTC)
            if self._verifier is None:
                outcome = ExecutionOutcome(
                    execution_id=exec_req.execution_id,
                    action_id=proposal.action_id,
                    approval_id=approval_req.approval_id,
                    action_type=proposal.action_type,
                    status=ExecutionStatus.VERIFICATION_REQUIRED,
                    verification_status=VerificationStatus.AMBIGUOUS,
                    verification_result=VerificationResult(
                        verification_status=VerificationStatus.AMBIGUOUS,
                        checked_at=finished_at,
                        details="Post-execution verification has not been run yet.",
                        is_mock=True,
                    ),
                    idempotency_key=proposal.idempotency_key,
                    payload_hash=proposal.payload_hash,
                    correlation_id=proposal.correlation_id,
                    started_at=exec_time,
                    completed_at=None,
                    execution_metadata={
                        "artifact_id": adapter_result.artifact_id,
                        "output_data": adapter_result.output_data,
                        "adapter_name": adapter_result.adapter_name,
                    },
                    is_mock=True,
                    execution_mode=ExecutionMode.MOCK_ADAPTER,
                )
                await self._execution_repo.save(outcome)
                await self._audit.record(
                    request_id=executor_identity.request_id,
                    event_type=AuditEventType.ACTION_VERIFICATION_REQUIRED,
                    access_decision="INFO",
                    reason_code="verification_required",
                    user_id=executor_identity.user_id,
                    canonical_role=executor_identity.role.value,
                    requesting_agent=proposal.source_agent.value,
                    metadata={
                        "action_id": str(proposal.action_id),
                        "execution_id": str(exec_req.execution_id),
                        "is_mock": True,
                    },
                )
                return outcome

            try:
                verification = await self._verifier.verify_and_record(
                    proposal=proposal,
                    execution_request=exec_req,
                    adapter_result=adapter_result,
                    checked_at=finished_at,
                )
            except Exception as exc:
                failed_verify_outcome = ExecutionOutcome(
                    execution_id=exec_req.execution_id,
                    action_id=proposal.action_id,
                    approval_id=approval_req.approval_id,
                    action_type=proposal.action_type,
                    status=ExecutionStatus.FAILED,
                    verification_status=VerificationStatus.FAILED,
                    verification_result=None,
                    idempotency_key=proposal.idempotency_key,
                    payload_hash=proposal.payload_hash,
                    correlation_id=proposal.correlation_id,
                    started_at=exec_time,
                    completed_at=finished_at,
                    failure_reason=f"Verification persistence or audit failed: {exc}",
                    execution_metadata={"execution_mode": ExecutionMode.MOCK_ADAPTER.value},
                    is_mock=True,
                    execution_mode=ExecutionMode.MOCK_ADAPTER,
                )
                with contextlib.suppress(Exception):
                    await self._execution_repo.save(failed_verify_outcome)
                await self._record_denial_audit(
                    actor_identity=executor_identity,
                    action_id=proposal.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=proposal.correlation_id,
                    reason_code="verification_persistence_failed",
                )
                return failed_verify_outcome
            if verification.verification_status == VerificationStatus.VERIFIED:
                final_status = ExecutionStatus.COMPLETED
                completed_at: datetime | None = finished_at
                failure_reason: str | None = None
                audit_event = AuditEventType.ACTION_EXECUTION_COMPLETED
                audit_decision: str = "ALLOW"
            elif verification.verification_status == VerificationStatus.FAILED:
                final_status = ExecutionStatus.FAILED
                completed_at = finished_at
                failure_reason = verification.details or "Post-execution verification failed."
                audit_event = AuditEventType.ACTION_EXECUTION_FAILED
                audit_decision = "DENY"
            else:
                final_status = ExecutionStatus.VERIFICATION_REQUIRED
                completed_at = None
                failure_reason = None
                audit_event = AuditEventType.ACTION_VERIFICATION_REQUIRED
                audit_decision = "INFO"

            verified_outcome = ExecutionOutcome(
                execution_id=exec_req.execution_id,
                action_id=proposal.action_id,
                approval_id=approval_req.approval_id,
                action_type=proposal.action_type,
                status=final_status,
                verification_status=verification.verification_status,
                verification_result=verification,
                idempotency_key=proposal.idempotency_key,
                payload_hash=proposal.payload_hash,
                correlation_id=proposal.correlation_id,
                started_at=exec_time,
                completed_at=completed_at,
                failure_reason=failure_reason,
                execution_metadata={
                    "artifact_id": adapter_result.artifact_id,
                    "output_data": adapter_result.output_data,
                    "adapter_name": adapter_result.adapter_name,
                },
                is_mock=True,
                execution_mode=ExecutionMode.MOCK_ADAPTER,
            )
            await self._execution_repo.save(verified_outcome)
            await self._audit.record(
                request_id=executor_identity.request_id,
                event_type=audit_event,
                access_decision="ALLOW"
                if audit_decision == "ALLOW"
                else ("DENY" if audit_decision == "DENY" else "INFO"),
                reason_code=verification.verification_status.value,
                user_id=executor_identity.user_id,
                canonical_role=executor_identity.role.value,
                requesting_agent=proposal.source_agent.value,
                metadata={
                    "action_id": str(proposal.action_id),
                    "execution_id": str(exec_req.execution_id),
                    "is_mock": True,
                },
            )
            return verified_outcome
