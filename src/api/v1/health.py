"""Health and readiness endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from src.config.settings import Settings, get_settings
from src.schemas.common import HealthResponse, ReadinessResponse

router = APIRouter(tags=["Health"])


SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.get("/health", response_model=HealthResponse, summary="Liveness check")
async def health_check(settings: SettingsDep) -> HealthResponse:
    """Return service liveness status."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
    )


@router.get("/ready", response_model=ReadinessResponse, summary="Readiness check")
async def readiness_check(
    request: Request, settings: SettingsDep
) -> ReadinessResponse | JSONResponse:
    """Return service readiness and downstream integration configuration status."""
    checks: dict[str, bool] = {
        "configuration_valid": True,
        **settings.integration_readiness(),
    }
    if settings.persistence_backend == "postgres":
        postgres_db = getattr(request.app.state, "postgres_db", None)
        db_reachable = False
        if postgres_db is not None:
            try:
                db_reachable = bool(await postgres_db.health_check())
            except Exception:
                db_reachable = False
        checks["database_reachable"] = db_reachable
        if not db_reachable:
            payload = ReadinessResponse(
                status="degraded",
                service=settings.app_name,
                version=settings.app_version,
                environment=settings.environment,
                checks=checks,
            )
            return JSONResponse(status_code=503, content=payload.model_dump(mode="json"))

    return ReadinessResponse(
        status="ready",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        checks=checks,
    )
