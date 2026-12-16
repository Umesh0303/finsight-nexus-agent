"""Phase 8 Step 5: Human-in-the-Loop (HITL) Approval Engine.

Manages approval request creation, concurrency-safe approval/rejection/cancellation,
expiration enforcement, separation of duties, payload-hash binding, and audit
events. Never executes actions directly.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from src.approvals.catalog import ALLOWLISTED_ACTION_CATALOG, is_restricted_action
from src.approvals.repository import ApprovalRepository
from src.approvals.risk_policy_evaluator import (
    DeterministicRiskPolicyEvaluator,
    PolicyEvaluationRequest,
    PolicyEvaluationStatus,
)
from src.approvals.schemas import (
    ApprovalDecision,
    ApprovalMetadata,
    ApprovalRequest,
    ApprovalStatus,
    compute_canonical_payload_hash,
)
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.execution.schemas import ActionProposal
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope, IdentityContext


class ApprovalEngineError(ValueError):
    """Structured error raised by HumanInTheLoopApprovalEngine."""

    def __init__(self, message: str, *, reason_code: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.status_code = status_code


class _LockEntry:
    """Reference-counted per-action lock entry."""

    __slots__ = ("lock", "waiters")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.waiters = 0


class BoundedActionLockRegistry:
    """Concurrency-safe, reference-counted per-action lock registry.

    Removes entries only when ``waiters == 0`` so no lock is ever evicted while
    held or awaited, bounding memory strictly to concurrently active actions.
    """

    def __init__(self) -> None:
        self._entries: dict[UUID, _LockEntry] = {}
        self._guard = asyncio.Lock()

    @property
    def active_lock_count(self) -> int:
        """Return the number of currently tracked per-action lock entries."""
        return len(self._entries)

    @contextlib.asynccontextmanager
    async def acquire(self, action_id: UUID) -> AsyncIterator[None]:
        async with self._guard:
            entry = self._entries.get(action_id)
            if entry is None:
                entry = _LockEntry()
                self._entries[action_id] = entry
            entry.waiters += 1

        await entry.lock.acquire()
        try:
            yield
        finally:
            entry.lock.release()
            async with self._guard:
                entry.waiters -= 1
                if entry.waiters == 0 and self._entries.get(action_id) is entry:
                    self._entries.pop(action_id, None)


class HumanInTheLoopApprovalEngine:
    """Concurrency-safe HITL approval lifecycle manager (separate from execution)."""

    def __init__(
        self,
        *,
        repository: ApprovalRepository,
        policy_evaluator: DeterministicRiskPolicyEvaluator,
        audit_service: AuditService,
    ) -> None:
        self._repo = repository
        self._policy_evaluator = policy_evaluator
        self._audit = audit_service
        self._lock_registry = BoundedActionLockRegistry()

    @property
    def active_lock_count(self) -> int:
        """Return count of currently active per-action locks."""
        return self._lock_registry.active_lock_count

    @staticmethod
    def _identity_can_inspect(identity: IdentityContext) -> bool:
        return (
            identity.account_status.strip().lower() == "active"
            and identity.role not in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
            and identity.authorized_scope != DataScope.NONE
            and ROLE_TO_SCOPE[identity.role] == identity.authorized_scope
        )

    @staticmethod
    def _can_view_approval(
        *,
        proposal: ActionProposal,
        approval: ApprovalRequest,
        caller_identity: IdentityContext,
    ) -> bool:
        if not HumanInTheLoopApprovalEngine._identity_can_inspect(caller_identity):
            return False
        if caller_identity.role == DashboardRole.ADMIN:
            return True
        if caller_identity.authorized_scope != approval.scope:
            return False
        catalog_entry = ALLOWLISTED_ACTION_CATALOG[proposal.action_type]
        if (
            caller_identity.role not in catalog_entry.permitted_roles
            or caller_identity.authorized_scope not in catalog_entry.permitted_scopes
        ):
            return False
        if caller_identity.user_id in {
            approval.requester_user_id,
            approval.approver_user_id,
        }:
            return True
        return approval.status == ApprovalStatus.PENDING_APPROVAL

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
        event_type: AuditEventType = AuditEventType.ACTION_POLICY_DENIED,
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
                event_type=event_type,
                access_decision="DENY",
                reason_code=reason_code,
                user_id=actor_identity.user_id,
                canonical_role=actor_identity.role.value,
                requesting_agent=source_agent,
                metadata=meta,
            )

    async def create_approval_request(
        self,
        *,
        proposal: ActionProposal,
        identity: IdentityContext,
        now: datetime | None = None,
    ) -> ApprovalRequest:
        """Validate policy & create a PENDING_APPROVAL request (never approves/executes)."""
        eval_time = now or datetime.now(UTC)

        # Idempotency & replay check before creating a new request
        existing = await self._repo.get_by_idempotency_key(proposal.idempotency_key)
        if existing is not None:
            existing_prop, existing_req = existing
            if (
                existing_prop.requester_user_id == identity.user_id
                and existing_prop.payload_hash == proposal.payload_hash
                and existing_prop.action_type == proposal.action_type
                and existing_prop.target_resource_id == proposal.target_resource_id
            ):
                return existing_req
            raise ApprovalEngineError(
                "Idempotency key conflicts with an existing approval request.",
                reason_code="idempotency_conflict",
                status_code=409,
            )

        policy_result = self._policy_evaluator.evaluate(
            PolicyEvaluationRequest(
                proposal=proposal,
                identity=identity,
                evaluated_at=eval_time,
            )
        )
        if (
            not policy_result.policy_allowed
            or policy_result.status != PolicyEvaluationStatus.APPROVAL_REQUIRED
            or policy_result.approval_ttl is None
        ):
            reason = (
                policy_result.rejection_reasons[0].code
                if policy_result.rejection_reasons
                else "policy_denied"
            )
            detail = (
                policy_result.rejection_reasons[0].message
                if policy_result.rejection_reasons
                else "Proposal denied by risk & policy evaluator."
            )
            await self._audit.record(
                request_id=identity.request_id,
                event_type=AuditEventType.ACTION_POLICY_DENIED,
                access_decision="DENY",
                reason_code=reason,
                user_id=identity.user_id,
                canonical_role=identity.role.value,
                requesting_agent=proposal.source_agent.value,
                metadata={
                    "action_id": str(proposal.action_id),
                    "action_type": proposal.action_type.value,
                },
            )
            raise ApprovalEngineError(detail, reason_code=reason, status_code=403)

        effective_expires_at = min(proposal.expires_at, eval_time + policy_result.approval_ttl)
        metadata = ApprovalMetadata(
            correlation_id=proposal.correlation_id,
            task_id=proposal.task_id,
            source_agent=proposal.source_agent,
            permitted_scope=identity.authorized_scope,
            requester_role=identity.role,
            approver_role=None,
            is_mock=True,
        )
        approval_request = ApprovalRequest(
            approval_id=uuid4(),
            action_id=proposal.action_id,
            requester_user_id=identity.user_id,
            approver_user_id=None,
            action_type=proposal.action_type,
            risk_tier=policy_result.authoritative_risk_tier or proposal.risk_tier,
            status=ApprovalStatus.PENDING_APPROVAL,
            requested_at=eval_time,
            expires_at=effective_expires_at,
            payload_hash=proposal.payload_hash,
            scope=identity.authorized_scope,
            correlation_id=proposal.correlation_id,
            metadata=metadata,
        )
        await self._repo.create(proposal, approval_request)

        await self._audit.record(
            request_id=identity.request_id,
            event_type=AuditEventType.APPROVAL_REQUESTED,
            access_decision="INFO",
            reason_code="approval_request_created",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            requesting_agent=proposal.source_agent.value,
            metadata={
                "action_id": str(proposal.action_id),
                "approval_id": str(approval_request.approval_id),
                "action_type": proposal.action_type.value,
                "risk_tier": approval_request.risk_tier.value,
                "is_mock": True,
            },
        )
        return approval_request

    async def submit_decision(
        self,
        *,
        decision: ApprovalDecision,
        approver_identity: IdentityContext,
        now: datetime | None = None,
    ) -> ApprovalRequest:
        """Record a human approve/reject decision with SoD, hash, and TTL enforcement."""
        decided_at = now or decision.decided_at
        if (
            approver_identity.account_status.strip().lower() != "active"
            or approver_identity.role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
            or approver_identity.authorized_scope == DataScope.NONE
            or ROLE_TO_SCOPE[approver_identity.role] != approver_identity.authorized_scope
        ):
            await self._record_denial_audit(
                actor_identity=approver_identity,
                action_id=decision.action_id,
                reason_code="unauthorized_approver",
                correlation_id=decision.correlation_id,
            )
            raise ApprovalEngineError(
                f"Role '{approver_identity.role.value}' is not authorized to decide approvals.",
                reason_code="unauthorized_approver",
                status_code=403,
            )

        if decision.approver_user_id != approver_identity.user_id:
            await self._record_denial_audit(
                actor_identity=approver_identity,
                action_id=decision.action_id,
                reason_code="approver_identity_mismatch",
                correlation_id=decision.correlation_id,
            )
            raise ApprovalEngineError(
                "Decision approver_user_id does not match trusted IdentityContext.",
                reason_code="approver_identity_mismatch",
                status_code=403,
            )

        async with self._lock_registry.acquire(decision.action_id):
            record = await self._repo.get_by_action_id(decision.action_id)
            if record is None:
                await self._record_denial_audit(
                    actor_identity=approver_identity,
                    action_id=decision.action_id,
                    reason_code="approval_not_found",
                    correlation_id=decision.correlation_id,
                )
                raise ApprovalEngineError(
                    f"Approval request for action '{decision.action_id}' not found.",
                    reason_code="approval_not_found",
                    status_code=404,
                )
            proposal, current = record

            if is_restricted_action(proposal.action_type.value):
                await self._record_denial_audit(
                    actor_identity=approver_identity,
                    action_id=current.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=current.correlation_id,
                    reason_code="restricted_action_prohibited",
                )
                raise ApprovalEngineError(
                    "Restricted Tier 3 actions cannot be approved.",
                    reason_code="restricted_action_prohibited",
                    status_code=403,
                )

            if current.status != ApprovalStatus.PENDING_APPROVAL:
                await self._record_denial_audit(
                    actor_identity=approver_identity,
                    action_id=current.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=current.correlation_id,
                    reason_code="approval_already_decided",
                )
                raise ApprovalEngineError(
                    f"Approval request is already in terminal state '{current.status.value}'.",
                    reason_code="approval_already_decided",
                    status_code=409,
                )

            if decided_at >= current.expires_at or decided_at < current.requested_at:
                if decided_at >= current.expires_at:
                    expired_req = current.model_copy(update={"status": ApprovalStatus.EXPIRED})
                    await self._repo.update_approval(current.action_id, expired_req)
                    await self._record_denial_audit(
                        actor_identity=approver_identity,
                        action_id=current.action_id,
                        task_id=proposal.task_id,
                        action_type=proposal.action_type.value,
                        source_agent=proposal.source_agent.value,
                        correlation_id=current.correlation_id,
                        reason_code="approval_expired",
                        event_type=AuditEventType.ACTION_EXPIRED,
                    )
                    raise ApprovalEngineError(
                        "Approval request has expired.",
                        reason_code="approval_expired",
                        status_code=410,
                    )
                await self._record_denial_audit(
                    actor_identity=approver_identity,
                    action_id=current.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=current.correlation_id,
                    reason_code="invalid_decision_timestamp",
                )
                raise ApprovalEngineError(
                    "Decision timestamp cannot precede approval requested_at.",
                    reason_code="invalid_decision_timestamp",
                    status_code=400,
                )

            # Separation of duties (no self-approval / self-rejection)
            if approver_identity.user_id == current.requester_user_id:
                await self._record_denial_audit(
                    actor_identity=approver_identity,
                    action_id=current.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=current.correlation_id,
                    reason_code="self_approval_prohibited",
                )
                raise ApprovalEngineError(
                    "Self-approval is strictly prohibited for Tier 1 and Tier 2 actions.",
                    reason_code="self_approval_prohibited",
                    status_code=403,
                )

            # Scope-isolated approver role authorization
            catalog_entry = ALLOWLISTED_ACTION_CATALOG[proposal.action_type]
            eligible_roles = {
                r
                for r in catalog_entry.permitted_roles
                if r not in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
                and (r == DashboardRole.ADMIN or ROLE_TO_SCOPE[r] == current.scope)
            }
            if (
                ROLE_TO_SCOPE[approver_identity.role] != approver_identity.authorized_scope
                or approver_identity.role not in eligible_roles
            ):
                await self._record_denial_audit(
                    actor_identity=approver_identity,
                    action_id=current.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=current.correlation_id,
                    reason_code="unauthorized_approver_role",
                )
                raise ApprovalEngineError(
                    f"Role '{approver_identity.role.value}' is not permitted to approve "
                    f"'{proposal.action_type.value}' in scope '{current.scope.value}'.",
                    reason_code="unauthorized_approver_role",
                    status_code=403,
                )

            # Verify canonical payload hash integrity
            computed_hash = compute_canonical_payload_hash(
                action_type=proposal.action_type,
                target_resource_type=proposal.target_resource_type.value,
                target_resource_id=proposal.target_resource_id,
                permitted_scope=proposal.permitted_scope,
                payload=proposal.proposed_parameters,
            )
            if (
                decision.expected_payload_hash != current.payload_hash
                or computed_hash != current.payload_hash
            ):
                await self._record_denial_audit(
                    actor_identity=approver_identity,
                    action_id=current.action_id,
                    task_id=proposal.task_id,
                    action_type=proposal.action_type.value,
                    source_agent=proposal.source_agent.value,
                    correlation_id=current.correlation_id,
                    reason_code="payload_hash_mismatch",
                )
                raise ApprovalEngineError(
                    "Approval payload hash mismatch; proposal may have been modified.",
                    reason_code="payload_hash_mismatch",
                    status_code=409,
                )

            updated_metadata = current.metadata.model_copy(
                update={"approver_role": approver_identity.role}
            )
            if decision.decision == ApprovalStatus.APPROVED:
                updated = ApprovalRequest(
                    approval_id=current.approval_id,
                    action_id=current.action_id,
                    requester_user_id=current.requester_user_id,
                    approver_user_id=approver_identity.user_id,
                    action_type=current.action_type,
                    risk_tier=current.risk_tier,
                    status=ApprovalStatus.APPROVED,
                    requested_at=current.requested_at,
                    expires_at=current.expires_at,
                    approved_at=decided_at,
                    rejected_at=None,
                    rejection_reason=None,
                    payload_hash=current.payload_hash,
                    scope=current.scope,
                    correlation_id=current.correlation_id,
                    metadata=updated_metadata,
                )
                event_type = AuditEventType.ACTION_APPROVED
                audit_decision: Literal["ALLOW", "DENY", "INFO"] = "ALLOW"
                reason_code = "action_approved"
            else:
                updated = ApprovalRequest(
                    approval_id=current.approval_id,
                    action_id=current.action_id,
                    requester_user_id=current.requester_user_id,
                    approver_user_id=approver_identity.user_id,
                    action_type=current.action_type,
                    risk_tier=current.risk_tier,
                    status=ApprovalStatus.REJECTED,
                    requested_at=current.requested_at,
                    expires_at=current.expires_at,
                    approved_at=None,
                    rejected_at=decided_at,
                    rejection_reason=decision.rejection_reason,
                    payload_hash=current.payload_hash,
                    scope=current.scope,
                    correlation_id=current.correlation_id,
                    metadata=updated_metadata,
                )
                event_type = AuditEventType.ACTION_REJECTED
                audit_decision = "DENY"
                reason_code = "action_rejected"

            await self._repo.update_approval(current.action_id, updated)
            await self._audit.record(
                request_id=approver_identity.request_id,
                event_type=event_type,
                access_decision=audit_decision,
                reason_code=reason_code,
                user_id=approver_identity.user_id,
                canonical_role=approver_identity.role.value,
                requesting_agent=proposal.source_agent.value,
                metadata={
                    "action_id": str(current.action_id),
                    "approval_id": str(current.approval_id),
                    "payload_hash": current.payload_hash,
                    "is_mock": True,
                },
            )
            return updated

    async def cancel_approval_request(
        self,
        *,
        action_id: UUID,
        actor_identity: IdentityContext,
    ) -> ApprovalRequest:
        """Cancel a pending approval request (requester or admin only)."""
        if (
            actor_identity.account_status.strip().lower() != "active"
            or actor_identity.role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
            or actor_identity.authorized_scope == DataScope.NONE
            or ROLE_TO_SCOPE[actor_identity.role] != actor_identity.authorized_scope
        ):
            raise ApprovalEngineError(
                "Actor is not authorized to cancel approval requests.",
                reason_code="unauthorized_actor",
                status_code=403,
            )

        async with self._lock_registry.acquire(action_id):
            record = await self._repo.get_by_action_id(action_id)
            if record is None:
                raise ApprovalEngineError(
                    f"Approval request for action '{action_id}' not found.",
                    reason_code="approval_not_found",
                    status_code=404,
                )
            proposal, current = record

            catalog_entry = ALLOWLISTED_ACTION_CATALOG[proposal.action_type]
            if actor_identity.role != DashboardRole.ADMIN and (
                actor_identity.user_id != current.requester_user_id
                or actor_identity.authorized_scope != current.scope
                or actor_identity.role not in catalog_entry.permitted_roles
                or actor_identity.authorized_scope not in catalog_entry.permitted_scopes
            ):
                raise ApprovalEngineError(
                    "Only an authorized requester in the active scope or an admin may cancel.",
                    reason_code="unauthorized_cancel",
                    status_code=403,
                )
            if current.status != ApprovalStatus.PENDING_APPROVAL:
                raise ApprovalEngineError(
                    f"Cannot cancel approval in status '{current.status.value}'.",
                    reason_code="invalid_state_transition",
                    status_code=409,
                )

            cancelled = current.model_copy(update={"status": ApprovalStatus.CANCELLED})
            await self._repo.update_approval(action_id, cancelled)
            await self._audit.record(
                request_id=actor_identity.request_id,
                event_type=AuditEventType.ACTION_CANCELLED,
                access_decision="INFO",
                reason_code="approval_cancelled",
                user_id=actor_identity.user_id,
                canonical_role=actor_identity.role.value,
                requesting_agent=proposal.source_agent.value,
                metadata={"action_id": str(action_id)},
            )
            return cancelled

    async def get_approval(
        self,
        *,
        action_id: UUID,
        caller_identity: IdentityContext,
    ) -> tuple[ActionProposal, ApprovalRequest]:
        """Return approval details only to its requester, decider, admin, or eligible reviewer."""
        if not self._identity_can_inspect(caller_identity):
            raise ApprovalEngineError(
                "Caller is not authorized to inspect approvals.",
                reason_code="unauthorized_caller",
                status_code=403,
            )
        record = await self._repo.get_by_action_id(action_id)
        if record is None:
            raise ApprovalEngineError(
                f"Approval request for action '{action_id}' not found.",
                reason_code="approval_not_found",
                status_code=404,
            )
        proposal, approval_req = record
        if not self._can_view_approval(
            proposal=proposal,
            approval=approval_req,
            caller_identity=caller_identity,
        ):
            await self._record_denial_audit(
                actor_identity=caller_identity,
                action_id=action_id,
                task_id=proposal.task_id,
                action_type=proposal.action_type.value,
                source_agent=proposal.source_agent.value,
                correlation_id=approval_req.correlation_id,
                reason_code="approval_visibility_denied",
            )
            raise ApprovalEngineError(
                "Caller is not authorized to inspect this approval request.",
                reason_code="cross_scope_access_denied",
                status_code=403,
            )
        return proposal, approval_req

    async def list_approvals_for_task(
        self,
        *,
        task_id: UUID,
        caller_identity: IdentityContext,
    ) -> list[tuple[ActionProposal, ApprovalRequest]]:
        """Filter approval records at the service boundary before they leave the API."""
        if not self._identity_can_inspect(caller_identity):
            raise ApprovalEngineError(
                "Caller is not authorized to inspect approvals.",
                reason_code="unauthorized_caller",
                status_code=403,
            )
        records = await self._repo.list_by_task_id(task_id)
        return [
            (proposal, approval)
            for proposal, approval in records
            if self._can_view_approval(
                proposal=proposal,
                approval=approval,
                caller_identity=caller_identity,
            )
        ]
