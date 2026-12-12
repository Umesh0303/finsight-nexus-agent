"""FastAPI application factory and lifespan management."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.exceptions import register_exception_handlers
from src.api.middleware import CorrelationIdMiddleware
from src.api.v1.router import api_v1_router
from src.audit.service import AuditService
from src.config.logging import configure_logging, get_logger
from src.config.settings import Settings, get_settings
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
    yield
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
    audit_service = AuditService()
    app.state.audit_service = audit_service
    app.state.permission_engine = PermissionEngine(audit_service=audit_service)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_allowed_origins,
        allow_credentials=resolved_settings.cors_allow_credentials,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
    )
    app.add_middleware(CorrelationIdMiddleware)

    register_exception_handlers(app)
    app.include_router(api_v1_router)

    return app


app = create_app()
