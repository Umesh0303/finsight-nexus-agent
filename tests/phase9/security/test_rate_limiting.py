"""Phase 9 Part F: Deterministic HTTP Rate-Limiting Tests."""

import asyncio
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import UserProfileRecord
from src.identity.resolver import IdentityService
from src.main import create_app
from tests.phase9.security.conftest import InMemoryProfileStore, make_hs256_jwt


class TestRateLimitingHardening:
    @pytest.mark.asyncio
    async def test_expensive_task_endpoint_enforces_429_and_retry_after(
        self, sec_settings: Settings
    ) -> None:
        rl_settings = sec_settings.model_copy(
            update={
                "rate_limit_enabled": True,
                "rate_limit_window_seconds": 60,
                "rate_limit_expensive_requests": 2,
                "rate_limit_auth_requests": 10,
            }
        )
        uid = uuid4()
        app = create_app(settings=rl_settings)
        app.state.identity_service = IdentityService(
            settings=rl_settings,
            jwt_verifier=SupabaseJWTVerifier(rl_settings),
            profile_store=InMemoryProfileStore(
                {
                    uid: UserProfileRecord(
                        user_id=uid, role="business_analyst", account_status="active"
                    )
                }
            ),
            audit_service=app.state.audit_service,
        )
        tok = make_hs256_jwt(sub=str(uid))

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r1 = await client.post(
                "/api/v1/agent/tasks",
                json={"query": "First allowed query"},
                headers={"Authorization": f"Bearer {tok}"},
            )
            r2 = await client.post(
                "/api/v1/agent/tasks",
                json={"query": "Second allowed query"},
                headers={"Authorization": f"Bearer {tok}"},
            )
            r3 = await client.post(
                "/api/v1/agent/tasks",
                json={"query": "Third rate-limited query"},
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert r1.status_code == 202
            assert r2.status_code == 202
            assert r3.status_code == 429
            assert int(r3.headers["Retry-After"]) >= 1
            assert r3.json()["error_code"] == "rate_limit_exceeded"
            assert tok not in r3.text

            bg = getattr(app.state, "background_tasks", set())
            if bg:
                await asyncio.gather(*list(bg), return_exceptions=True)

    @pytest.mark.asyncio
    async def test_concurrent_requests_cannot_bypass_rate_limit(
        self, sec_settings: Settings
    ) -> None:
        rl_settings = sec_settings.model_copy(
            update={
                "rate_limit_enabled": True,
                "rate_limit_window_seconds": 60,
                "rate_limit_unauthenticated_requests": 3,
            }
        )
        app = create_app(settings=rl_settings)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            responses = await asyncio.gather(
                *[client.get(f"/api/v1/agent/actions/{uuid4()}") for _ in range(8)]
            )
        codes = [r.status_code for r in responses]
        # First 3 reach auth (401); remaining 5 are blocked at rate limiter (429)
        assert codes.count(401) == 3
        assert codes.count(429) == 5

    @pytest.mark.asyncio
    async def test_untrusted_proxy_headers_ignored_and_disabled_mode_allows_burst(
        self, sec_settings: Settings
    ) -> None:
        rl_settings = sec_settings.model_copy(
            update={
                "rate_limit_enabled": True,
                "rate_limit_unauthenticated_requests": 1,
                "rate_limit_trusted_proxies": [],
            }
        )
        app = create_app(settings=rl_settings)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r1 = await client.get(
                f"/api/v1/agent/actions/{uuid4()}",
                headers={"X-Forwarded-For": "1.2.3.4", "X-User-ID": "spoofed-user"},
            )
            r2 = await client.get(
                f"/api/v1/agent/actions/{uuid4()}",
                headers={"X-Forwarded-For": "5.6.7.8", "X-User-ID": "other-spoof"},
            )
            assert r1.status_code == 401
            assert r2.status_code == 429

        # Configurable disable for development/testing
        disabled_settings = sec_settings.model_copy(update={"rate_limit_enabled": False})
        app_off = create_app(settings=disabled_settings)
        async with AsyncClient(
            transport=ASGITransport(app=app_off), base_url="http://testserver"
        ) as client:
            codes = [
                (await client.get(f"/api/v1/agent/actions/{uuid4()}")).status_code
                for _ in range(5)
            ]
            assert all(c == 401 for c in codes)
