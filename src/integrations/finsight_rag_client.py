"""Authenticated FinSight RAG HTTP client implementing FinSightRAGClient (fail-closed)."""

from __future__ import annotations

from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.api.exceptions import AppError
from src.config.logging import get_logger
from src.config.settings import Settings

logger = get_logger(__name__)


class FinSightRAGRecord(BaseModel):
    """Validated provenance-bearing chunk returned by FinSight RAG API."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    source_id: str = Field(min_length=1, max_length=256)
    content: str = Field(min_length=1, max_length=16000)
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class HttpFinSightRAGClient:
    """User-JWT-authenticated FinSight RAG client (never falls back to synthetic data)."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 10.0,
        max_retries: int = 1,
    ) -> None:
        self._settings = settings
        self._http_client = http_client
        self._timeout_seconds = timeout_seconds
        self._max_retries = max(0, max_retries)

    async def query_knowledge_base(
        self, *, user_jwt: str, query: str, top_k: int = 5
    ) -> list[dict[str, Any]]:
        """Query FinSight RAG /api/v1/chat using the caller's verified JWT."""
        base_url = self._settings.finsight_rag_api_url.strip().rstrip("/")
        if not base_url:
            raise AppError(
                "FinSight RAG integration is not configured.",
                status_code=503,
                error_code="rag_not_configured",
            )
        if not user_jwt or not user_jwt.strip():
            raise AppError(
                "Authenticated user JWT is required for FinSight RAG access.",
                status_code=401,
                error_code="missing_bearer_token",
            )

        url = f"{base_url}/api/v1/chat"
        headers: dict[str, str] = {
            "Authorization": f"Bearer {user_jwt}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        api_key = self._settings.finsight_rag_api_key.get_secret_value()
        if api_key:
            headers["X-API-Key"] = api_key

        clamped_top_k = min(max(top_k, 1), 20)
        payload = {"query": query, "top_k": clamped_top_k}

        resp: httpx.Response | None = None
        for attempt in range(self._max_retries + 1):
            try:
                if self._http_client is not None:
                    resp = await self._http_client.post(url, headers=headers, json=payload)
                else:
                    async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
                        resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code in {429, 500, 502, 503, 504} and attempt < self._max_retries:
                    continue
                break
            except httpx.HTTPError as exc:
                if attempt >= self._max_retries:
                    logger.warning("finsight_rag_unavailable", exc_type=type(exc).__name__)
                    raise AppError(
                        "FinSight RAG service is unavailable.",
                        status_code=503,
                        error_code="rag_unavailable",
                    ) from exc

        if resp is None:
            raise AppError(
                "FinSight RAG service is unavailable.",
                status_code=503,
                error_code="rag_unavailable",
            )

        if resp.status_code in {401, 403}:
            raise AppError(
                "FinSight RAG access was denied.",
                status_code=resp.status_code,
                error_code="rag_access_denied",
            )
        if resp.status_code >= 400:
            logger.warning("finsight_rag_http_error", status_code=resp.status_code)
            raise AppError(
                "FinSight RAG query failed.",
                status_code=502,
                error_code="rag_request_failed",
            )

        try:
            body = resp.json()
        except ValueError as exc:
            raise AppError(
                "FinSight RAG returned invalid JSON.",
                status_code=502,
                error_code="rag_invalid_response",
            ) from exc

        raw_items: Any = body.get("sources") if isinstance(body, dict) else body
        if not isinstance(raw_items, list):
            raise AppError(
                "FinSight RAG returned an unexpected response shape.",
                status_code=502,
                error_code="rag_invalid_response",
            )

        validated: list[dict[str, Any]] = []
        for item in raw_items:
            try:
                record = FinSightRAGRecord.model_validate(item)
            except ValidationError as exc:
                raise AppError(
                    "FinSight RAG source record failed validation.",
                    status_code=502,
                    error_code="rag_invalid_response",
                ) from exc
            validated.append(record.model_dump())
        return validated
