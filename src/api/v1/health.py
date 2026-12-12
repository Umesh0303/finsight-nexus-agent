"""Health and readiness endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends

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
async def readiness_check(settings: SettingsDep) -> ReadinessResponse:
    """Return service readiness and downstream integration configuration status."""
    checks: dict[str, bool] = {
        "configuration_valid": True,
        **settings.integration_readiness(),
    }
    return ReadinessResponse(
        status="ready",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        checks=checks,
    )
