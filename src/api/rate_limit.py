"""In-memory single-worker HTTP rate limiter and FastAPI middleware.

Limitations:
    State is stored in-process using asyncio synchronization and does not
    synchronize across multiple worker processes or survive process restarts.
    Distributed Redis/shared-store backing is required for multi-worker production.
"""

import asyncio
import hashlib
import math
import time
from collections import deque

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import ASGIApp

from src.api.middleware import CORRELATION_ID_HEADER
from src.config.settings import Settings
from src.schemas.common import ErrorResponse

_EXPENSIVE_POST_PREFIXES = ("/api/v1/agent/tasks", "/api/v1/agent/actions")
_PROTECTED_PREFIXES = ("/api/v1/agent", "/api/v1/audit")


class InMemoryRateLimiter:
    """Concurrency-safe sliding-window in-memory rate limiter."""

    def __init__(
        self,
        *,
        window_seconds: int = 60,
        max_tracked_keys: int = 10_000,
    ) -> None:
        self._window_seconds = window_seconds
        self._max_tracked_keys = max_tracked_keys
        self._buckets: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def check_and_record(
        self, *, key: str, limit: int, now: float | None = None
    ) -> tuple[bool, int]:
        """Atomically check limit and record request; returns (allowed, retry_after_s)."""
        ts = now if now is not None else time.monotonic()
        cutoff = ts - self._window_seconds
        async with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self._max_tracked_keys:
                    self._prune_expired(cutoff)
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                oldest = bucket[0]
                retry_after = max(1, math.ceil(self._window_seconds - (ts - oldest)))
                return False, retry_after

            bucket.append(ts)
            return True, 0

    def _prune_expired(self, cutoff: float) -> None:
        expired = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
        for k in expired:
            self._buckets.pop(k, None)


def resolve_client_ip(request: Request, trusted_proxies: list[str]) -> str:
    """Resolve client IP without trusting X-Forwarded-For from untrusted peers."""
    peer_ip = request.client.host if request.client and request.client.host else "unknown"
    if peer_ip in trusted_proxies:
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            candidate = forwarded.split(",")[0].strip()
            if candidate:
                return candidate
    return peer_ip


def build_rate_limit_key(request: Request, *, tier: str, trusted_proxies: list[str]) -> str:
    """Build non-PII rate-limit key using hashed bearer token or trusted client IP."""
    auth_header = request.headers.get("Authorization", "")
    parts = auth_header.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        token_fp = hashlib.sha256(parts[1].strip().encode("utf-8")).hexdigest()[:16]
        return f"{tier}:tok:{token_fp}"
    client_ip = resolve_client_ip(request, trusted_proxies)
    return f"{tier}:ip:{client_ip}"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Enforces configurable per-tier rate limits on protected API routes."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings: Settings,
        limiter: InMemoryRateLimiter | None = None,
    ) -> None:
        super().__init__(app)
        self._settings = settings
        self._limiter = limiter or InMemoryRateLimiter(
            window_seconds=settings.rate_limit_window_seconds
        )

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not self._settings.rate_limit_enabled:
            return await call_next(request)

        path = request.url.path
        if not path.startswith(_PROTECTED_PREFIXES):
            return await call_next(request)

        auth_header = request.headers.get("Authorization", "")
        has_bearer = auth_header.lower().startswith("bearer ") and len(auth_header) > 7

        if not has_bearer:
            tier = "unauth"
            limit = self._settings.rate_limit_unauthenticated_requests
        elif request.method == "POST" and path.startswith(_EXPENSIVE_POST_PREFIXES):
            tier = "expensive"
            limit = self._settings.rate_limit_expensive_requests
        else:
            tier = "auth"
            limit = self._settings.rate_limit_auth_requests

        key = build_rate_limit_key(
            request,
            tier=tier,
            trusted_proxies=self._settings.rate_limit_trusted_proxies,
        )
        allowed, retry_after = await self._limiter.check_and_record(key=key, limit=limit)
        if not allowed:
            correlation_id = getattr(
                request.state,
                "correlation_id",
                request.headers.get(CORRELATION_ID_HEADER, "unknown"),
            )
            payload = ErrorResponse(
                error_code="rate_limit_exceeded",
                message="Rate limit exceeded. Please retry later.",
                correlation_id=correlation_id,
            )
            return JSONResponse(
                status_code=429,
                content=payload.model_dump(mode="json"),
                headers={"Retry-After": str(retry_after)},
            )

        return await call_next(request)
