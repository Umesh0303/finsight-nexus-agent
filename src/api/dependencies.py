"""Reusable FastAPI dependencies for auth, identity, roles, agents, and tools."""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.agents.nexus.orchestrator import NexusOrchestrator
from src.api.exceptions import AuthenticationError, AuthorizationError
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.settings import Settings, get_settings
from src.data_access.supabase_repo import SupabasePostgRESTRepository, SupabaseProfileStore
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import DashboardRole, IdentityContext
from src.identity.resolver import IdentityService
from src.memory.task_store import InMemoryTaskRepository
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest, PermissionDecision
from src.schemas.tasks import AgentName

_bearer_scheme = HTTPBearer(auto_error=False)


def get_audit_service(request: Request) -> AuditService:
    """Return application-scoped AuditService."""
    service = getattr(request.app.state, "audit_service", None)
    if isinstance(service, AuditService):
        return service
    service = AuditService()
    request.app.state.audit_service = service
    return service


def get_permission_engine(
    request: Request,
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> PermissionEngine:
    """Return application-scoped PermissionEngine."""
    engine = getattr(request.app.state, "permission_engine", None)
    if isinstance(engine, PermissionEngine):
        return engine
    engine = PermissionEngine(audit_service=audit_service)
    request.app.state.permission_engine = engine
    return engine


def get_task_repository(request: Request) -> InMemoryTaskRepository:
    """Return application-scoped development task repository."""
    repo = getattr(request.app.state, "task_repository", None)
    if isinstance(repo, InMemoryTaskRepository):
        return repo
    repo = InMemoryTaskRepository()
    request.app.state.task_repository = repo
    return repo


def get_nexus_orchestrator(
    request: Request,
    permission_engine: Annotated[PermissionEngine, Depends(get_permission_engine)],
) -> NexusOrchestrator:
    """Return application-scoped NexusOrchestrator."""
    orch = getattr(request.app.state, "nexus_orchestrator", None)
    if isinstance(orch, NexusOrchestrator):
        return orch
    orch = NexusOrchestrator(permission_engine=permission_engine)
    request.app.state.nexus_orchestrator = orch
    return orch


def get_identity_service(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> IdentityService:
    """Return IdentityService (supports test override on app.state.identity_service)."""
    override = getattr(request.app.state, "identity_service", None)
    if isinstance(override, IdentityService):
        return override
    verifier = SupabaseJWTVerifier(settings)
    repo = SupabasePostgRESTRepository(settings)
    profile_store = SupabaseProfileStore(repo)
    return IdentityService(
        settings=settings,
        jwt_verifier=verifier,
        profile_store=profile_store,
        audit_service=audit_service,
    )


async def get_bearer_token(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> str:
    """Extract bearer token or fail-closed with 401 + audit event."""
    request_id = getattr(request.state, "correlation_id", "unknown")
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        await audit_service.record(
            request_id=request_id,
            event_type=AuditEventType.AUTH_FAILURE,
            access_decision="DENY",
            reason_code="missing_bearer_token",
        )
        raise AuthenticationError(
            "Missing or invalid Authorization bearer header.",
            error_code="missing_bearer_token",
        )
    return credentials.credentials


async def get_identity_context(
    request: Request,
    token: Annotated[str, Depends(get_bearer_token)],
    identity_service: Annotated[IdentityService, Depends(get_identity_service)],
) -> IdentityContext:
    """Authenticate bearer JWT and resolve trusted server-side IdentityContext."""
    request_id = getattr(request.state, "correlation_id", "unknown")
    return await identity_service.resolve_identity(token=token, request_id=request_id)


IdentityDep = Annotated[IdentityContext, Depends(get_identity_context)]


def require_dashboard_roles(
    *allowed_roles: DashboardRole,
) -> Callable[[IdentityContext, AuditService], Coroutine[Any, Any, IdentityContext]]:
    """Dependency factory enforcing canonical dashboard role allowlist."""
    allowed_set = frozenset(allowed_roles)

    async def _dependency(
        identity: IdentityDep,
        audit_service: Annotated[AuditService, Depends(get_audit_service)],
    ) -> IdentityContext:
        if identity.role not in allowed_set:
            await audit_service.record(
                request_id=identity.request_id,
                event_type=AuditEventType.PERMISSION_VIOLATION,
                access_decision="DENY",
                reason_code="dashboard_role_not_permitted",
                user_id=identity.user_id,
                canonical_role=identity.role.value,
            )
            raise AuthorizationError(
                "Your dashboard role is not authorized for this endpoint.",
                error_code="dashboard_role_not_permitted",
            )
        return identity

    return _dependency


def require_agent_access(
    agent: AgentName,
) -> Callable[[IdentityContext, PermissionEngine], Coroutine[Any, Any, AgentExecutionContext]]:
    """Dependency factory authorizing invocation of a specific agent."""

    async def _dependency(
        identity: IdentityDep,
        permission_engine: Annotated[PermissionEngine, Depends(get_permission_engine)],
    ) -> AgentExecutionContext:
        return await permission_engine.authorize_agent(
            identity=identity,
            agent=agent,
            issued_by="api_gateway",
        )

    return _dependency


async def authorize_tool_request(
    *,
    identity: IdentityContext,
    agent_ctx: AgentExecutionContext,
    data_request: CustomerDataRequest,
    permission_engine: PermissionEngine,
) -> PermissionDecision:
    """Helper for endpoint/service-level tool authorization checks."""
    return await permission_engine.authorize_data_request(
        identity=identity,
        agent_ctx=agent_ctx,
        data_request=data_request,
    )
