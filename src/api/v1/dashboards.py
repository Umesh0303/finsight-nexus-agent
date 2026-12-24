"""API v1 endpoints for ATLAS interactive business dashboards."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from src.agents.atlas.agent import AtlasAgent
from src.agents.atlas.dashboard_store import DashboardRepository, InMemoryDashboardRepository
from src.agents.atlas.schemas import AtlasDashboardContract
from src.api.dependencies import get_identity_context
from src.identity.models import DashboardRole, IdentityContext
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName

router = APIRouter(prefix="/agent/dashboards", tags=["dashboards"])

_ALLOWED_DASHBOARD_ROLES = frozenset({DashboardRole.ADMIN, DashboardRole.BUSINESS_ANALYST})


class DashboardGenerateRequest(BaseModel):
    """Request payload for generating or filtering an ATLAS interactive dashboard."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str = Field(
        default="Generate an interactive business intelligence dashboard",
        min_length=3,
        max_length=1000,
    )
    period_label: str = Field(default="current_period", min_length=1, max_length=64)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    filters: dict[str, Any] = Field(default_factory=dict)


def _require_dashboard_role(identity: IdentityContext) -> None:
    if identity.account_status.strip().lower() != "active":
        raise HTTPException(status_code=403, detail="Account is not active.")
    if identity.role not in _ALLOWED_DASHBOARD_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Role is not authorized to access ATLAS business dashboards.",
        )


def _get_dashboard_repo(request: Request) -> DashboardRepository:
    repo = getattr(request.app.state, "dashboard_repository", None)
    if repo is None:
        repo = InMemoryDashboardRepository()
        request.app.state.dashboard_repository = repo
    return repo


def _get_permission_engine(request: Request) -> PermissionEngine:
    return request.app.state.permission_engine  # type: ignore[no-any-return]


@router.post("/generate", response_model=AtlasDashboardContract)
async def generate_dashboard(
    body: DashboardGenerateRequest,
    request: Request,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
) -> AtlasDashboardContract:
    """Generate and persist an interactive ATLAS dashboard using authorized tools."""
    _require_dashboard_role(identity)
    perm = _get_permission_engine(request)
    agent_ctx = await perm.authorize_agent(
        identity=identity,
        agent=AgentName.ATLAS,
        issued_by="api_gateway",
    )
    atlas = AtlasAgent(permission_engine=perm)
    analysis = await atlas.analyze(
        identity=identity,
        agent_ctx=agent_ctx,
        query=body.query,
        currency=body.currency.upper(),
        period_label=body.period_label,
        filters=body.filters,
    )
    if analysis.dashboard is None:
        raise HTTPException(status_code=500, detail="Dashboard generation failed.")
    repo = _get_dashboard_repo(request)
    await repo.save(
        analysis.dashboard,
        generated_by=identity.user_id,
        generated_by_role=identity.role.value,
    )
    return analysis.dashboard


@router.get("/{dashboard_id}", response_model=AtlasDashboardContract)
async def get_dashboard(
    dashboard_id: str,
    request: Request,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
) -> AtlasDashboardContract:
    """Retrieve a previously generated ATLAS interactive dashboard by ID."""
    _require_dashboard_role(identity)
    repo = _get_dashboard_repo(request)
    dashboard = await repo.get(dashboard_id)
    if dashboard is None:
        raise HTTPException(status_code=404, detail="Dashboard was not found.")
    return dashboard
