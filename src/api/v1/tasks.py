"""Versioned agent task endpoints (Phase 1 contract & lifecycle stubs).

Authentication (Phase 2) and NEXUS/LangGraph orchestration (Phase 3+) are not yet active;
these endpoints define the stable v1 API contract and return 501 Not Implemented until enabled.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status

from src.api.dependencies import require_dashboard_roles
from src.api.exceptions import AppError
from src.identity.models import DashboardRole, IdentityContext
from src.schemas.tasks import (
    AgentTaskCreateRequest,
    AgentTaskStatusResponse,
    AgentTaskSubmissionResponse,
)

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


def _not_implemented(endpoint: str) -> AppError:
    return AppError(
        message=(
            f"Endpoint '{endpoint}' is reserved in Phase 1/2 and will be enabled in "
            "Phase 3 (NEXUS Orchestrator)."
        ),
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        error_code="not_implemented_phase_2",
    )


@router.post(
    "",
    response_model=AgentTaskSubmissionResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit an asynchronous multi-agent task (Phase 3+)",
)
async def submit_agent_task(
    payload: AgentTaskCreateRequest,
    identity: AuthorizedAgentUserDep,
) -> AgentTaskSubmissionResponse:
    """Validate auth, role, and task submission payload; reserved for Phase 3."""
    _ = (payload, identity)
    raise _not_implemented("POST /api/v1/agent/tasks")


@router.get(
    "/{request_id}",
    response_model=AgentTaskStatusResponse,
    summary="Get asynchronous agent task status (Phase 3+)",
)
async def get_agent_task_status(
    request_id: UUID,
    identity: AuthorizedAgentUserDep,
) -> AgentTaskStatusResponse:
    """Reserve task status polling contract (auth & role enforced)."""
    _ = (request_id, identity)
    raise _not_implemented("GET /api/v1/agent/tasks/{request_id}")


@router.get(
    "/{request_id}/events",
    summary="Stream asynchronous agent task events via SSE (Phase 3+)",
)
async def stream_agent_task_events(
    request_id: UUID,
    identity: AuthorizedAgentUserDep,
) -> None:
    """Reserve optional SSE task event stream contract (auth & role enforced)."""
    _ = (request_id, identity)
    raise _not_implemented("GET /api/v1/agent/tasks/{request_id}/events")
