"""Versioned Phase 8 HITL approval and controlled execution endpoints."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from src.api.dependencies import (
    get_approval_engine,
    get_approval_repository,
    get_execution_engine,
    get_execution_repository,
    get_identity_context,
)
from src.approvals.engine import ApprovalEngineError, HumanInTheLoopApprovalEngine
from src.approvals.repository import InMemoryApprovalRepository
from src.approvals.schemas import ApprovalDecision, ApprovalRequest, ApprovalStatus
from src.execution.engine import ControlledActionExecutionEngine, ExecutionEngineError
from src.execution.repository import InMemoryExecutionRepository
from src.execution.schemas import ActionProposal, ExecutionOutcome
from src.identity.models import DashboardRole, IdentityContext

router = APIRouter(prefix="/agent", tags=["actions"])


class ActionApprovalActionBody(BaseModel):
    """Caller payload for approving or rejecting an action proposal."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    expected_payload_hash: str = Field(..., min_length=64, max_length=64)
    rejection_reason: str | None = Field(default=None, max_length=1000)


class ActionDetailsResponse(BaseModel):
    """Combined view of an ActionProposal, ApprovalRequest, and optional ExecutionOutcome."""

    model_config = ConfigDict(frozen=True)

    proposal: ActionProposal
    approval: ApprovalRequest
    execution: ExecutionOutcome | None = None


@router.get("/tasks/{task_id}/actions", response_model=list[ActionDetailsResponse])
async def list_task_actions(
    task_id: UUID,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
    approval_repo: Annotated[InMemoryApprovalRepository, Depends(get_approval_repository)],
    execution_repo: Annotated[InMemoryExecutionRepository, Depends(get_execution_repository)],
) -> list[ActionDetailsResponse]:
    """List action proposals for a task within the caller's authorized scope."""
    if identity.role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}:
        raise HTTPException(status_code=403, detail="Role not authorized to view actions.")
    records = await approval_repo.list_by_task_id(task_id)
    visible: list[ActionDetailsResponse] = []
    for proposal, approval in records:
        if (
            identity.role != DashboardRole.ADMIN
            and identity.user_id != approval.requester_user_id
            and identity.authorized_scope != approval.scope
        ):
            continue
        outcome = await execution_repo.get_by_action_id(proposal.action_id)
        visible.append(
            ActionDetailsResponse(proposal=proposal, approval=approval, execution=outcome)
        )
    return visible


@router.get("/actions/{action_id}", response_model=ActionDetailsResponse)
async def get_action_details(
    action_id: UUID,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
    approval_engine: Annotated[HumanInTheLoopApprovalEngine, Depends(get_approval_engine)],
    execution_repo: Annotated[InMemoryExecutionRepository, Depends(get_execution_repository)],
) -> ActionDetailsResponse:
    """Retrieve a single action proposal, its approval state, and execution outcome."""
    try:
        proposal, approval = await approval_engine.get_approval(
            action_id=action_id, caller_identity=identity
        )
    except ApprovalEngineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason_code) from exc
    outcome = await execution_repo.get_by_action_id(action_id)
    return ActionDetailsResponse(proposal=proposal, approval=approval, execution=outcome)


@router.post("/actions/{action_id}/approve", response_model=ApprovalRequest)
async def approve_action(
    action_id: UUID,
    body: ActionApprovalActionBody,
    request: Request,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
    approval_engine: Annotated[HumanInTheLoopApprovalEngine, Depends(get_approval_engine)],
) -> ApprovalRequest:
    """Approve a pending action proposal (never executes directly)."""
    corr_id = getattr(request.state, "correlation_id", identity.request_id)
    try:
        decision = ApprovalDecision(
            action_id=action_id,
            decision=ApprovalStatus.APPROVED,
            approver_user_id=identity.user_id,
            expected_payload_hash=body.expected_payload_hash,
            decided_at=datetime.now(UTC),
            correlation_id=corr_id,
        )
        return await approval_engine.submit_decision(
            decision=decision, approver_identity=identity
        )
    except ApprovalEngineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason_code) from exc


@router.post("/actions/{action_id}/reject", response_model=ApprovalRequest)
async def reject_action(
    action_id: UUID,
    body: ActionApprovalActionBody,
    request: Request,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
    approval_engine: Annotated[HumanInTheLoopApprovalEngine, Depends(get_approval_engine)],
) -> ApprovalRequest:
    """Reject a pending action proposal (permanently blocks execution)."""
    corr_id = getattr(request.state, "correlation_id", identity.request_id)
    try:
        decision = ApprovalDecision(
            action_id=action_id,
            decision=ApprovalStatus.REJECTED,
            approver_user_id=identity.user_id,
            expected_payload_hash=body.expected_payload_hash,
            decided_at=datetime.now(UTC),
            rejection_reason=body.rejection_reason,
            correlation_id=corr_id,
        )
        return await approval_engine.submit_decision(
            decision=decision, approver_identity=identity
        )
    except ValueError as exc:
        if isinstance(exc, ApprovalEngineError):
            raise HTTPException(status_code=exc.status_code, detail=exc.reason_code) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/actions/{action_id}/cancel", response_model=ApprovalRequest)
async def cancel_action(
    action_id: UUID,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
    approval_engine: Annotated[HumanInTheLoopApprovalEngine, Depends(get_approval_engine)],
) -> ApprovalRequest:
    """Cancel a pending approval request."""
    try:
        return await approval_engine.cancel_approval_request(
            action_id=action_id, actor_identity=identity
        )
    except ApprovalEngineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason_code) from exc


@router.post("/actions/{action_id}/execute", response_model=ExecutionOutcome)
async def execute_action(
    action_id: UUID,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
    execution_engine: Annotated[ControlledActionExecutionEngine, Depends(get_execution_engine)],
) -> ExecutionOutcome:
    """Separate endpoint to execute an approved, unexpired action via mock adapter."""
    try:
        return await execution_engine.execute_approved_action(
            action_id=action_id,
            executor_identity=identity,
            requester_identity=identity,
        )
    except ExecutionEngineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason_code) from exc
