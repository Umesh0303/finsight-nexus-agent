"""Versioned agent task endpoints powered by NEXUS LangGraph orchestrator.

Note: In-memory task storage and active_tasks cancellation registry apply to a
single worker process and do not support distributed multi-worker cancellation.
"""

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status

from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import AggregatedTaskResult
from src.api.dependencies import (
    get_audit_service,
    get_nexus_orchestrator,
    get_task_repository,
    require_dashboard_roles,
)
from src.api.exceptions import AppError, ResourceNotFoundError
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.logging import get_logger
from src.identity.models import DashboardRole, IdentityContext
from src.memory.task_store import InMemoryTaskRepository, TaskRecord
from src.schemas.tasks import (
    AgentTaskCreateRequest,
    AgentTaskStatusResponse,
    AgentTaskSubmissionResponse,
    TaskStatus,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/agent/tasks", tags=["Agent Tasks"])

AuthorizedAgentUserDep = Annotated[
    IdentityContext,
    Depends(
        require_dashboard_roles(
            DashboardRole.ADMIN,
            DashboardRole.RISK_ANALYST,
            DashboardRole.BUSINESS_ANALYST,
        )
    ),
]


async def _execute_task_in_background(
    *,
    task_id: UUID,
    identity: IdentityContext,
    query: str,
    customer_id: UUID | None,
    orchestrator: NexusOrchestrator,
    task_repo: InMemoryTaskRepository,
    audit_service: AuditService,
    active_tasks: dict[UUID, asyncio.Task[None]],
) -> None:
    """Run NEXUS orchestration asynchronously and persist state transitions."""
    current = await task_repo.get_task(task_id)
    if current is not None and current.status == TaskStatus.CANCELLED:
        return

    await task_repo.update_task(task_id, status=TaskStatus.RUNNING)
    try:
        final_status, plan, result, error = await orchestrator.run_task(
            task_id=task_id,
            identity=identity,
            query=query,
            customer_id=customer_id,
        )
        await task_repo.update_task(
            task_id,
            status=final_status,
            plan=plan,
            result=result,
            error=error,
        )
        event_type = (
            AuditEventType.TASK_COMPLETED
            if final_status == TaskStatus.COMPLETED
            else AuditEventType.TASK_FAILED
        )
        await audit_service.record(
            request_id=identity.request_id,
            event_type=event_type,
            access_decision="ALLOW" if final_status == TaskStatus.COMPLETED else "INFO",
            reason_code=f"task_{final_status.value}",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            metadata={"task_id": str(task_id)},
        )
    except asyncio.CancelledError:
        await task_repo.update_task(
            task_id,
            status=TaskStatus.CANCELLED,
            error="Task was cancelled.",
        )
        await audit_service.record(
            request_id=identity.request_id,
            event_type=AuditEventType.TASK_CANCELLED,
            access_decision="INFO",
            reason_code="task_cancelled",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            metadata={"task_id": str(task_id)},
        )
    except Exception as exc:
        logger.exception("nexus_background_task_failed", task_id=str(task_id))
        await task_repo.update_task(
            task_id,
            status=TaskStatus.FAILED,
            error=f"Task execution failed: {type(exc).__name__}",
        )
        await audit_service.record(
            request_id=identity.request_id,
            event_type=AuditEventType.TASK_FAILED,
            access_decision="INFO",
            reason_code="task_execution_error",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            metadata={"task_id": str(task_id)},
        )
    finally:
        active_tasks.pop(task_id, None)


def _ensure_task_access(record: TaskRecord | None, identity: IdentityContext) -> TaskRecord:
    """Enforce owner/admin visibility without leaking other users' task existence."""
    if record is None:
        raise ResourceNotFoundError("Agent task was not found.", error_code="task_not_found")
    if identity.role != DashboardRole.ADMIN and record.owner_user_id != identity.user_id:
        raise ResourceNotFoundError("Agent task was not found.", error_code="task_not_found")
    return record


def _to_status_response(record: TaskRecord) -> AgentTaskStatusResponse:
    return AgentTaskStatusResponse(
        request_id=record.task_id,
        status=record.status,
        selected_agents=record.selected_agents,
        result=record.result.model_dump(mode="json") if record.result else None,
        limitations=record.result.limitations if record.result else [],
        error=record.error,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


@router.post(
    "",
    response_model=AgentTaskSubmissionResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit an asynchronous multi-agent task to NEXUS",
)
async def submit_agent_task(
    request: Request,
    payload: AgentTaskCreateRequest,
    identity: AuthorizedAgentUserDep,
    task_repo: Annotated[InMemoryTaskRepository, Depends(get_task_repository)],
    orchestrator: Annotated[NexusOrchestrator, Depends(get_nexus_orchestrator)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> AgentTaskSubmissionResponse:
    """Create an async NEXUS task and return its tracking ID immediately."""
    record, is_new = await task_repo.create_task(
        owner_user_id=identity.user_id,
        owner_role=identity.role.value,
        query=payload.query,
        customer_id=payload.customer_id,
        idempotency_key=payload.idempotency_key,
    )

    if is_new:
        await audit_service.record(
            request_id=identity.request_id,
            event_type=AuditEventType.TASK_SUBMITTED,
            access_decision="ALLOW",
            reason_code="task_submitted",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            metadata={"task_id": str(record.task_id)},
        )
        bg_tasks: set[asyncio.Task[None]] = getattr(
            request.app.state, "background_tasks", set()
        )
        request.app.state.background_tasks = bg_tasks
        active_tasks: dict[UUID, asyncio.Task[None]] = getattr(
            request.app.state, "active_tasks", {}
        )
        request.app.state.active_tasks = active_tasks

        bg_task = asyncio.create_task(
            _execute_task_in_background(
                task_id=record.task_id,
                identity=identity,
                query=payload.query,
                customer_id=payload.customer_id,
                orchestrator=orchestrator,
                task_repo=task_repo,
                audit_service=audit_service,
                active_tasks=active_tasks,
            )
        )
        active_tasks[record.task_id] = bg_task
        bg_tasks.add(bg_task)
        bg_task.add_done_callback(bg_tasks.discard)

    return AgentTaskSubmissionResponse(
        request_id=record.task_id,
        status=record.status,
        created_at=record.created_at,
        status_url=f"/api/v1/agent/tasks/{record.task_id}",
        events_url=f"/api/v1/agent/tasks/{record.task_id}/result",
    )


@router.get(
    "/{task_id}",
    response_model=AgentTaskStatusResponse,
    summary="Get asynchronous agent task status",
)
async def get_agent_task_status(
    task_id: UUID,
    identity: AuthorizedAgentUserDep,
    task_repo: Annotated[InMemoryTaskRepository, Depends(get_task_repository)],
) -> AgentTaskStatusResponse:
    """Return task lifecycle status and metadata."""
    record = _ensure_task_access(await task_repo.get_task(task_id), identity)
    return _to_status_response(record)


@router.post(
    "/{task_id}/cancel",
    response_model=AgentTaskStatusResponse,
    summary="Cancel an in-progress or queued agent task",
)
async def cancel_agent_task(
    request: Request,
    task_id: UUID,
    identity: AuthorizedAgentUserDep,
    task_repo: Annotated[InMemoryTaskRepository, Depends(get_task_repository)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> AgentTaskStatusResponse:
    """Cancel an owned (or admin-authorized) task idempotently."""
    record = _ensure_task_access(await task_repo.get_task(task_id), identity)

    if record.status in {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.REJECTED}:
        raise AppError(
            f"Cannot cancel task in terminal status '{record.status.value}'.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="task_already_finished",
        )

    if record.status == TaskStatus.CANCELLED:
        return _to_status_response(record)

    active_tasks: dict[UUID, asyncio.Task[None]] = getattr(
        request.app.state, "active_tasks", {}
    )
    running_task = active_tasks.get(task_id)
    if running_task is not None and not running_task.done():
        running_task.cancel()
        await asyncio.gather(running_task, return_exceptions=True)

    updated = await task_repo.update_task(
        task_id,
        status=TaskStatus.CANCELLED,
        error="Task was cancelled.",
    )
    active_tasks.pop(task_id, None)

    await audit_service.record(
        request_id=identity.request_id,
        event_type=AuditEventType.TASK_CANCELLED,
        access_decision="ALLOW",
        reason_code="task_cancelled_by_user",
        user_id=identity.user_id,
        canonical_role=identity.role.value,
        metadata={"task_id": str(task_id)},
    )
    return _to_status_response(updated or record)


@router.get(
    "/{task_id}/result",
    response_model=AggregatedTaskResult,
    summary="Get validated aggregated result for a completed agent task",
)
async def get_agent_task_result(
    task_id: UUID,
    identity: AuthorizedAgentUserDep,
    task_repo: Annotated[InMemoryTaskRepository, Depends(get_task_repository)],
) -> AggregatedTaskResult:
    """Return the validated AggregatedTaskResult once task execution completes."""
    record = _ensure_task_access(await task_repo.get_task(task_id), identity)
    if record.status in {
        TaskStatus.PENDING,
        TaskStatus.QUEUED,
        TaskStatus.PLANNING,
        TaskStatus.RUNNING,
    }:
        raise AppError(
            "Task execution is still in progress.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="task_in_progress",
        )
    if record.result is None:
        raise AppError(
            record.error or "Task did not produce a result.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="task_result_unavailable",
        )
    return record.result
