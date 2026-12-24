"""FastAPI application factory and lifespan management."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.agents.nexus.orchestrator import NexusOrchestrator
from src.api.exceptions import register_exception_handlers
from src.api.middleware import CorrelationIdMiddleware
from src.api.rate_limit import RateLimitMiddleware
from src.api.v1.router import api_v1_router
from src.audit.service import AuditService
from src.config.logging import configure_logging, get_logger
from src.config.settings import Settings, get_settings
from src.data_access.db import PostgresDatabase
from src.data_access.phase19_postgres_repos import (
    PostgresDashboardRepository,
    PostgresFraudCaseRepository,
)
from src.data_access.postgres_repos import PostgresAuditRepository, PostgresTaskRepository
from src.fraud_cases.repository import InMemoryFraudCaseRepository
from src.memory.task_store import InMemoryTaskRepository, TaskRepository
from src.permissions.controller import PermissionEngine

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup configuration validation and clean shutdown."""
    settings: Settings = app.state.settings
    logger.info(
        "service_starting",
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        integration_readiness=settings.integration_readiness(),
    )
    db: PostgresDatabase | None = getattr(app.state, "postgres_db", None)
    try:
        if db is not None:
            await db.open()
            if hasattr(db, "verify_non_privileged_runtime_role"):
                await db.verify_non_privileged_runtime_role()
        yield
    finally:
        bg_tasks: set[asyncio.Task[None]] = getattr(app.state, "background_tasks", set())
        if bg_tasks:
            await asyncio.gather(*list(bg_tasks), return_exceptions=True)
        if db is not None:
            await db.close()
        logger.info("service_stopping", app_name=settings.app_name)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging(
        log_level=resolved_settings.log_level,
        log_json=resolved_settings.log_json,
    )

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        debug=resolved_settings.debug,
        docs_url="/docs" if resolved_settings.environment != "production" else None,
        redoc_url="/redoc" if resolved_settings.environment != "production" else None,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.dependency_overrides[get_settings] = lambda: resolved_settings
    if resolved_settings.persistence_backend == "postgres":
        postgres_db = PostgresDatabase(resolved_settings)
        app.state.postgres_db = postgres_db
        audit_service = AuditService(repository=PostgresAuditRepository(postgres_db))
        task_repository: TaskRepository = PostgresTaskRepository(postgres_db)
        dashboard_repository: Any = PostgresDashboardRepository(postgres_db)
        fraud_case_repository: Any = PostgresFraudCaseRepository(postgres_db)
    else:
        app.state.postgres_db = None
        audit_service = AuditService()
        task_repository = InMemoryTaskRepository()
        dashboard_repository = None
        fraud_case_repository = InMemoryFraudCaseRepository()
    permission_engine = PermissionEngine(audit_service=audit_service)
    app.state.audit_service = audit_service
    app.state.permission_engine = permission_engine
    app.state.task_repository = task_repository
    if dashboard_repository is not None:
        app.state.dashboard_repository = dashboard_repository
    app.state.fraud_case_repository = fraud_case_repository
    app.state.nexus_orchestrator = NexusOrchestrator(
        permission_engine=permission_engine,
        settings=resolved_settings,
        postgres_db=app.state.postgres_db,
    )
    app.state.background_tasks = set()
    app.state.active_tasks = {}

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_allowed_origins,
        allow_credentials=resolved_settings.cors_allow_credentials,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
    )
    app.add_middleware(RateLimitMiddleware, settings=resolved_settings)
    app.add_middleware(CorrelationIdMiddleware)

    register_exception_handlers(app)
    app.include_router(api_v1_router)

    return app


# The ASGI entrypoint uses injected environment variables, never an implicit .env file.
app = create_app(settings=Settings(_env_file=None))
