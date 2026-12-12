"""Role-protected security audit log query endpoint (Phase 2)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.api.dependencies import get_audit_service, require_dashboard_roles
from src.audit.models import AuditEvent, AuditEventType
from src.audit.service import AuditService
from src.identity.models import DashboardRole, IdentityContext

router = APIRouter(prefix="/audit", tags=["Audit"])

AuditViewerDep = Annotated[
    IdentityContext,
    Depends(require_dashboard_roles(DashboardRole.ADMIN, DashboardRole.RISK_ANALYST)),
]


@router.get("/logs", response_model=list[AuditEvent], summary="Query security audit events")
async def list_audit_logs(
    identity: AuditViewerDep,
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
    event_type: AuditEventType | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AuditEvent]:
    """Return security audit events scoped to the caller's role."""
    user_filter = None if identity.role == DashboardRole.ADMIN else identity.user_id
    return await audit_service.list_events(
        user_id=user_filter,
        event_type=event_type,
        limit=limit,
    )
