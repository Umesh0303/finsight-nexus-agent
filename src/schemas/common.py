"""Shared Pydantic v2 schemas for errors and health/readiness responses."""

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    """Standardized error envelope returned by centralized exception handlers."""

    error_code: str
    message: str
    details: Any = None
    correlation_id: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class HealthResponse(BaseModel):
    """Liveness response for GET /api/v1/health."""

    status: Literal["ok"] = "ok"
    service: str
    version: str
    environment: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ReadinessResponse(BaseModel):
    """Readiness response for GET /api/v1/ready."""

    status: Literal["ready", "degraded"]
    service: str
    version: str
    environment: str
    checks: dict[str, bool]
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
