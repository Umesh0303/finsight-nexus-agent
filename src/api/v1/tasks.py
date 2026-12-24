"""Versioned agent task endpoints powered by NEXUS LangGraph orchestrator.

Note: In-memory task storage and active_tasks cancellation registry apply to a
single worker process and do not support distributed multi-worker cancellation.
"""

import asyncio
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import AggregatedTaskResult
from src.api.dependencies import (
    get_audit_service,
    get_bearer_token,
    get_identity_service,
    get_nexus_orchestrator,
    get_task_repository,
    require_dashboard_roles,
)
from src.api.exceptions import AppError, AuthorizationError, ResourceNotFoundError
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.logging import get_logger
from src.config.settings import Settings, get_settings
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.identity.resolver import IdentityService
from src.memory.task_store import TaskRecord, TaskRepository, is_task_access_authorized
from src.schemas.tasks import (
    AgentTaskCreateRequest,
    AgentTaskEventsResponse,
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
            DashboardRole.BUSINESS_ANALYST,
            DashboardRole.RISK_ANALYST,
        )
    ),
]


async def _execute_task_in_background(
    *,
    task_id: UUID,
    identity: IdentityContext,
    query: str,
    customer_id: str | UUID | None,
    token: str,
    identity_service: IdentityService,
    orchestrator: NexusOrchestrator,
    task_repo: TaskRepository,
    audit_service: AuditService,
    active_tasks: dict[UUID, asyncio.Task[None]],
) -> None:
    """Run NEXUS orchestration asynchronously and persist state transitions."""
    try:
        current = await task_repo.get_task(
            task_id,
            actor_user_id=identity.user_id,
            is_admin=identity.role == DashboardRole.ADMIN,
            actor_role=identity.role,
            actor_scope=identity.authorized_scope,
        )
        if current is None:
            logger.warning("background_task_owner_check_failed", task_id=str(task_id))
            return
        if current.status == TaskStatus.CANCELLED:
            return

        try:
            fresh_identity = await identity_service.resolve_identity(
                token=token,
                request_id=identity.request_id,
            )
            if (
                fresh_identity.user_id != identity.user_id
                or fresh_identity.role != identity.role
                or fresh_identity.account_status != identity.account_status
                or fresh_identity.authorized_scope != identity.authorized_scope
                or fresh_identity.account_status.strip().lower() != "active"
                or fresh_identity.role
                in {
                    DashboardRole.CUSTOMER,
                    DashboardRole.UNASSIGNED,
                }
                or fresh_identity.authorized_scope == DataScope.NONE
            ):
                raise AppError(
                    "Task owner authorization changed before execution.",
                    status_code=403,
                    error_code="task_identity_changed",
                )
        except AppError as exc:
            updated = await task_repo.update_task(
                task_id,
                actor_user_id=identity.user_id,
                is_admin=identity.role == DashboardRole.ADMIN,
                actor_role=identity.role,
                actor_scope=identity.authorized_scope,
                expected_status=TaskStatus.QUEUED,
                status=TaskStatus.REJECTED,
                error="Task owner authorization could not be revalidated.",
            )
            if updated is None:
                logger.error("background_task_revalidation_update_failed", task_id=str(task_id))
                return
            await audit_service.record(
                request_id=identity.request_id,
                event_type=AuditEventType.TASK_FAILED,
                access_decision="DENY",
                reason_code="task_authorization_revalidation_failed",
                user_id=identity.user_id,
                canonical_role=identity.role.value,
                metadata={"task_id": str(task_id), "revalidation_error": exc.error_code},
            )
            return

        running_record = await task_repo.update_task(
            task_id,
            actor_user_id=fresh_identity.user_id,
            is_admin=fresh_identity.role == DashboardRole.ADMIN,
            actor_role=fresh_identity.role,
            actor_scope=fresh_identity.authorized_scope,
            expected_status=TaskStatus.QUEUED,
            status=TaskStatus.RUNNING,
        )
        if running_record is None:
            logger.info("background_task_not_claimed", task_id=str(task_id))
            return
        final_status, plan, result, error = await orchestrator.run_task(
            task_id=task_id,
            identity=fresh_identity,
            query=query,
            customer_id=customer_id,
        )
        final_record = await task_repo.update_task(
            task_id,
            actor_user_id=fresh_identity.user_id,
            is_admin=fresh_identity.role == DashboardRole.ADMIN,
            actor_role=fresh_identity.role,
            actor_scope=fresh_identity.authorized_scope,
            expected_status=TaskStatus.RUNNING,
            status=final_status,
            plan=plan,
            result=result,
            error=error,
        )
        if final_record is None:
            current_record = await task_repo.get_task(
                task_id,
                actor_user_id=fresh_identity.user_id,
                is_admin=fresh_identity.role == DashboardRole.ADMIN,
                actor_role=fresh_identity.role,
                actor_scope=fresh_identity.authorized_scope,
            )
            if current_record is None or current_record.status != TaskStatus.CANCELLED:
                logger.warning(
                    "background_task_final_update_lost",
                    task_id=str(task_id),
                    current_status=(
                        current_record.status.value if current_record is not None else "missing"
                    ),
                )
            return
        event_type = (
            AuditEventType.TASK_COMPLETED
            if final_status in {TaskStatus.COMPLETED, TaskStatus.PARTIAL}
            else AuditEventType.TASK_FAILED
        )
        await audit_service.record(
            request_id=identity.request_id,
            event_type=event_type,
            access_decision="ALLOW"
            if final_status in {TaskStatus.COMPLETED, TaskStatus.PARTIAL}
            else "INFO",
            reason_code=f"task_{final_status.value}",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            metadata={"task_id": str(task_id)},
        )
    except asyncio.CancelledError:
        await task_repo.update_task(
            task_id,
            actor_user_id=identity.user_id,
            is_admin=identity.role == DashboardRole.ADMIN,
            actor_role=identity.role,
            actor_scope=identity.authorized_scope,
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
            actor_user_id=identity.user_id,
            is_admin=identity.role == DashboardRole.ADMIN,
            actor_role=identity.role,
            actor_scope=identity.authorized_scope,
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
    """Enforce owner/role/scope visibility without leaking other users' task existence."""
    if (
        record is None
        or identity.account_status.strip().lower() != "active"
        or not is_task_access_authorized(
            record,
            actor_user_id=identity.user_id,
            is_admin=identity.role == DashboardRole.ADMIN,
            actor_role=identity.role,
            actor_scope=identity.authorized_scope,
        )
    ):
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


class CustomerLookupProtocol(Protocol):
    """Authoritative server-side customer existence and scope verifier."""

    async def customer_exists(
        self, *, customer_id: str, identity: IdentityContext
    ) -> bool: ...


def get_customer_lookup(request: Request) -> CustomerLookupProtocol | None:
    """Return optional authoritative customer lookup when overridden or live-DB enabled."""
    override = getattr(request.app.state, "customer_lookup", None)
    if override is not None:
        return override  # type: ignore[no-any-return]
    return None


async def _authorize_requested_customer_id(
    *,
    identity: IdentityContext,
    customer_id: str | UUID | None,
    audit_service: AuditService,
    customer_lookup: CustomerLookupProtocol | None = None,
) -> str | UUID | None:
    """Validate that the caller's server-resolved role permits task-level customer_id."""
    if customer_id is None:
        return None
    if identity.role not in {
        DashboardRole.ADMIN,
        DashboardRole.BUSINESS_ANALYST,
        DashboardRole.RISK_ANALYST,
    }:
        await audit_service.record(
            request_id=identity.request_id,
            event_type=AuditEventType.INVALID_CUSTOMER_SCOPE,
            access_decision="DENY",
            reason_code="customer_scope_not_authorized",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            metadata={"has_customer_id": True},
        )
        raise AuthorizationError(
            f"Role '{identity.role.value}' is not authorized to supply a customer_id.",
            error_code="customer_scope_not_authorized",
        )
    if customer_lookup is not None:
        exists = await customer_lookup.customer_exists(
            customer_id=str(customer_id),
            identity=identity,
        )
        if not exists:
            await audit_service.record(
                request_id=identity.request_id,
                event_type=AuditEventType.INVALID_CUSTOMER_SCOPE,
                access_decision="DENY",
                reason_code="customer_not_found_or_unauthorized",
                user_id=identity.user_id,
                canonical_role=identity.role.value,
                metadata={"has_customer_id": True},
            )
            raise AuthorizationError(
                "Requested customer_id was not found or is not authorized.",
                error_code="customer_not_found_or_unauthorized",
            )
    return customer_id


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
    token: Annotated[str, Depends(get_bearer_token)],
    identity_service: Annotated[IdentityService, Depends(get_identity_service)],
    task_repo: Annotated[TaskRepository, Depends(get_task_repository)],
    orchestrator: Annotated[NexusOrchestrator, Depends(get_nexus_orchestrator)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
    settings: Annotated[Settings, Depends(get_settings)],
    customer_lookup: Annotated[CustomerLookupProtocol | None, Depends(get_customer_lookup)],
) -> AgentTaskSubmissionResponse:
    """Create an async NEXUS task and return its tracking ID immediately."""
    authorized_customer_id = await _authorize_requested_customer_id(
        identity=identity,
        customer_id=payload.customer_id,
        audit_service=audit_service,
        customer_lookup=customer_lookup,
    )
    record, is_new = await task_repo.create_task(
        owner_user_id=identity.user_id,
        owner_role=identity.role.value,
        query=payload.query,
        customer_id=authorized_customer_id,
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
            metadata={
                "task_id": str(record.task_id),
                "task_execution_mode": settings.task_execution_mode,
                "has_customer_id": authorized_customer_id is not None,
            },
        )
        if settings.task_execution_mode == "inline":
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
                    customer_id=authorized_customer_id,
                    token=token,
                    identity_service=identity_service,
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
        events_url=f"/api/v1/agent/tasks/{record.task_id}/events",
        result_url=f"/api/v1/agent/tasks/{record.task_id}/result",
    )


@router.get(
    "/{task_id}",
    response_model=AgentTaskStatusResponse,
    summary="Get asynchronous agent task status",
)
async def get_agent_task_status(
    task_id: UUID,
    identity: AuthorizedAgentUserDep,
    task_repo: Annotated[TaskRepository, Depends(get_task_repository)],
) -> AgentTaskStatusResponse:
    """Return task lifecycle status and metadata."""
    record = _ensure_task_access(
        await task_repo.get_task(
            task_id,
            actor_user_id=identity.user_id,
            is_admin=identity.role == DashboardRole.ADMIN,
            actor_role=identity.role,
            actor_scope=identity.authorized_scope,
        ),
        identity,
    )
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
    task_repo: Annotated[TaskRepository, Depends(get_task_repository)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> AgentTaskStatusResponse:
    """Cancel an owned (or admin-authorized) task idempotently."""
    record = _ensure_task_access(
        await task_repo.get_task(
            task_id,
            actor_user_id=identity.user_id,
            is_admin=identity.role == DashboardRole.ADMIN,
            actor_role=identity.role,
            actor_scope=identity.authorized_scope,
        ),
        identity,
    )

    if record.status in {
        TaskStatus.COMPLETED,
        TaskStatus.PARTIAL,
        TaskStatus.BLOCKED,
        TaskStatus.FAILED,
        TaskStatus.REJECTED,
    }:
        raise AppError(
            f"Cannot cancel task in terminal status '{record.status.value}'.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="task_already_finished",
        )

    if record.status == TaskStatus.CANCELLED:
        return _to_status_response(record)

    active_tasks: dict[UUID, asyncio.Task[None]] = getattr(request.app.state, "active_tasks", {})
    running_task = active_tasks.get(task_id)
    if running_task is not None and not running_task.done():
        running_task.cancel()
        await asyncio.gather(running_task, return_exceptions=True)

    updated = await task_repo.update_task(
        task_id,
        actor_user_id=identity.user_id,
        is_admin=identity.role == DashboardRole.ADMIN,
        actor_role=identity.role,
        actor_scope=identity.authorized_scope,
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
    "/{task_id}/events",
    response_model=AgentTaskEventsResponse,
    summary="Get lifecycle and audit events for an agent task",
)
async def get_agent_task_events(
    task_id: UUID,
    identity: AuthorizedAgentUserDep,
    task_repo: Annotated[TaskRepository, Depends(get_task_repository)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> AgentTaskEventsResponse:
    """Return sanitized task-scoped lifecycle/audit events for authorized callers."""
    record = _ensure_task_access(
        await task_repo.get_task(
            task_id,
            actor_user_id=identity.user_id,
            is_admin=identity.role == DashboardRole.ADMIN,
            actor_role=identity.role,
            actor_scope=identity.authorized_scope,
        ),
        identity,
    )
    user_filter = None if identity.role == DashboardRole.ADMIN else identity.user_id
    events = await audit_service.list_task_events(
        task_id=task_id,
        user_id=user_filter,
        limit=limit,
        offset=offset,
        ascending=True,
    )
    task_id_str = str(task_id)
    task_events = [
        event for event in events if str(event.metadata.get("task_id", "")) == task_id_str
    ]
    return AgentTaskEventsResponse(
        request_id=record.task_id,
        status=record.status,
        events=task_events,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


@router.get(
    "/{task_id}/result",
    response_model=AggregatedTaskResult,
    summary="Get validated aggregated result for a completed agent task",
)
async def get_agent_task_result(
    task_id: UUID,
    identity: AuthorizedAgentUserDep,
    task_repo: Annotated[TaskRepository, Depends(get_task_repository)],
) -> AggregatedTaskResult:
    """Return the validated AggregatedTaskResult once task execution completes."""
    record = _ensure_task_access(
        await task_repo.get_task(
            task_id,
            actor_user_id=identity.user_id,
            is_admin=identity.role == DashboardRole.ADMIN,
            actor_role=identity.role,
            actor_scope=identity.authorized_scope,
        ),
        identity,
    )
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
