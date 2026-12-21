"""Reusable FastAPI dependencies for auth, identity, roles, agents, and tools."""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.agents.nexus.orchestrator import NexusOrchestrator
from src.api.exceptions import AuthenticationError, AuthorizationError
from src.approvals.engine import HumanInTheLoopApprovalEngine
from src.approvals.repository import ApprovalRepository, InMemoryApprovalRepository
from src.approvals.risk_policy_evaluator import DeterministicRiskPolicyEvaluator
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.settings import Settings, get_settings
from src.data_access.db import PostgresDatabase
from src.data_access.postgres_repos import (
    PostgresApprovalRepository,
    PostgresExecutionRepository,
    PostgresTaskRepository,
    PostgresVerificationRepository,
)
from src.data_access.supabase_repo import SupabasePostgRESTRepository, SupabaseProfileStore
from src.execution.adapters import AllowlistedAdapterRegistry
from src.execution.engine import ControlledActionExecutionEngine
from src.execution.repository import ExecutionRepository, InMemoryExecutionRepository
from src.execution.verifier import (
    DeterministicVerificationEngine,
    InMemoryVerificationRepository,
    VerificationRepository,
)
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import DashboardRole, IdentityContext
from src.identity.resolver import IdentityService
from src.memory.task_store import InMemoryTaskRepository, TaskRepository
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


def get_task_repository(request: Request) -> TaskRepository:
    """Return application-scoped task repository (memory or postgres)."""
    repo = getattr(request.app.state, "task_repository", None)
    if repo is not None:
        return repo  # type: ignore[no-any-return]
    db: PostgresDatabase | None = getattr(request.app.state, "postgres_db", None)
    resolved: TaskRepository = (
        PostgresTaskRepository(db) if db is not None else InMemoryTaskRepository()
    )
    request.app.state.task_repository = resolved
    return resolved


def get_nexus_orchestrator(
    request: Request,
    permission_engine: Annotated[PermissionEngine, Depends(get_permission_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> NexusOrchestrator:
    """Return application-scoped NexusOrchestrator."""
    orch = getattr(request.app.state, "nexus_orchestrator", None)
    if isinstance(orch, NexusOrchestrator):
        return orch
    postgres_db: PostgresDatabase | None = getattr(request.app.state, "postgres_db", None)
    orch = NexusOrchestrator(
        permission_engine=permission_engine,
        settings=settings,
        postgres_db=postgres_db,
    )
    request.app.state.nexus_orchestrator = orch
    return orch


def get_approval_repository(request: Request) -> ApprovalRepository:
    """Return application-scoped Phase 8/10 approval repository."""
    repo = getattr(request.app.state, "approval_repository", None)
    if repo is not None:
        return repo  # type: ignore[no-any-return]
    db: PostgresDatabase | None = getattr(request.app.state, "postgres_db", None)
    resolved: ApprovalRepository = (
        PostgresApprovalRepository(db) if db is not None else InMemoryApprovalRepository()
    )
    request.app.state.approval_repository = resolved
    return resolved


def get_execution_repository(request: Request) -> ExecutionRepository:
    """Return application-scoped Phase 8/10 execution repository."""
    repo = getattr(request.app.state, "execution_repository", None)
    if repo is not None:
        return repo  # type: ignore[no-any-return]
    db: PostgresDatabase | None = getattr(request.app.state, "postgres_db", None)
    resolved: ExecutionRepository = (
        PostgresExecutionRepository(db) if db is not None else InMemoryExecutionRepository()
    )
    request.app.state.execution_repository = resolved
    return resolved


def get_verification_repository(request: Request) -> VerificationRepository:
    """Return application-scoped Phase 8/10 verification repository."""
    repo = getattr(request.app.state, "verification_repository", None)
    if repo is not None:
        return repo  # type: ignore[no-any-return]
    db: PostgresDatabase | None = getattr(request.app.state, "postgres_db", None)
    resolved: VerificationRepository = (
        PostgresVerificationRepository(db)
        if db is not None
        else InMemoryVerificationRepository()
    )
    request.app.state.verification_repository = resolved
    return resolved


def get_approval_engine(
    request: Request,
    approval_repo: Annotated[ApprovalRepository, Depends(get_approval_repository)],
    permission_engine: Annotated[PermissionEngine, Depends(get_permission_engine)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> HumanInTheLoopApprovalEngine:
    """Return application-scoped HumanInTheLoopApprovalEngine."""
    engine = getattr(request.app.state, "approval_engine", None)
    if isinstance(engine, HumanInTheLoopApprovalEngine):
        return engine
    evaluator = DeterministicRiskPolicyEvaluator(permission_engine=permission_engine)
    engine = HumanInTheLoopApprovalEngine(
        repository=approval_repo,
        policy_evaluator=evaluator,
        audit_service=audit_service,
    )
    request.app.state.approval_engine = engine
    return engine


def get_execution_engine(
    request: Request,
    approval_repo: Annotated[ApprovalRepository, Depends(get_approval_repository)],
    execution_repo: Annotated[ExecutionRepository, Depends(get_execution_repository)],
    verification_repo: Annotated[
        VerificationRepository, Depends(get_verification_repository)
    ],
    permission_engine: Annotated[PermissionEngine, Depends(get_permission_engine)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> ControlledActionExecutionEngine:
    """Return application-scoped ControlledActionExecutionEngine."""
    engine = getattr(request.app.state, "execution_engine", None)
    if isinstance(engine, ControlledActionExecutionEngine):
        return engine
    evaluator = DeterministicRiskPolicyEvaluator(permission_engine=permission_engine)
    verifier = DeterministicVerificationEngine(
        repository=verification_repo,
        audit_service=audit_service,
    )
    engine = ControlledActionExecutionEngine(
        approval_repository=approval_repo,
        execution_repository=execution_repo,
        adapter_registry=AllowlistedAdapterRegistry(),
        policy_evaluator=evaluator,
        permission_engine=permission_engine,
        audit_service=audit_service,
        verifier=verifier,
    )
    request.app.state.execution_engine = engine
    return engine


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
