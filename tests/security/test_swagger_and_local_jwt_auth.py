"""Regression tests for Swagger Bearer auth and local Supabase JWT configuration."""

import time
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.audit.service import AuditService
from src.config.settings import Settings, get_settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import UserProfileRecord
from src.identity.resolver import IdentityService
from src.main import create_app

_TEST_SECRET = "test-only-hs256-signing-key-32-bytes-minimum"
_WRONG_SECRET = "wrong-hs256-signing-key-32-bytes-minimum-key"
_TEST_ISSUER = "https://example.supabase.co/auth/v1"


class _InMemoryProfileStore:
    """Isolated profile store stub for authenticated HTTP regression tests."""

    def __init__(self, profiles: dict[UUID, UserProfileRecord]) -> None:
        self._profiles = profiles

    async def get_user_profile(
        self, *, user_id: UUID, user_jwt: str
    ) -> UserProfileRecord | None:
        return self._profiles.get(user_id)


def _make_settings(*, audience: str = "authenticated") -> Settings:
    return Settings(
        _env_file=None,
        environment="development",
        persistence_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(_TEST_SECRET),
        supabase_jwt_issuer=_TEST_ISSUER,
        supabase_jwt_audience=audience,
        supabase_allowed_jwt_algorithms=["HS256", "RS256", "ES256"],
    )


def _mint_token(
    *,
    user_id: UUID,
    aud: str = "authenticated",
    exp_offset: int = 300,
    secret: str = _TEST_SECRET,
) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "iss": _TEST_ISSUER,
        "aud": aud,
        "exp": now + exp_offset,
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def _build_app(settings: Settings, profiles: dict[UUID, UserProfileRecord]) -> Any:
    app = create_app(settings=settings)
    app.dependency_overrides[get_settings] = lambda: settings
    audit_service = (
        app.state.audit_service
        if isinstance(app.state.audit_service, AuditService)
        else AuditService()
    )
    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_InMemoryProfileStore(profiles),
        audit_service=audit_service,
    )
    return app


@pytest.mark.asyncio
async def test_swagger_openapi_exposes_http_bearer_scheme() -> None:
    settings = _make_settings()
    app = _build_app(settings, {})
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get("/openapi.json")
        assert resp.status_code == 200
        schema = resp.json()
        schemes = schema.get("components", {}).get("securitySchemes", {})
        assert "HTTPBearer" in schemes
        assert schemes["HTTPBearer"]["type"] == "http"
        assert schemes["HTTPBearer"]["scheme"] == "bearer"
        task_post = schema["paths"]["/api/v1/agent/tasks"]["post"]
        assert {"HTTPBearer": []} in task_post.get("security", [])


@pytest.mark.asyncio
async def test_missing_jwt_audience_configuration_returns_401_auth_not_configured() -> None:
    uid = uuid4()
    settings = _make_settings(audience="")
    app = _build_app(
        settings,
        {uid: UserProfileRecord(user_id=uid, role="risk_analyst", account_status="active")},
    )
    token = _mint_token(user_id=uid)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "Analyze customer risk"},
        )
        assert resp.status_code == 401
        body = resp.json()
        assert body["error_code"] == "auth_not_configured"
        assert "JWT audience is not configured" in body["message"]


@pytest.mark.asyncio
async def test_invalid_audience_expired_invalid_signature_and_missing_token_rejected() -> None:
    uid = uuid4()
    settings = _make_settings(audience="authenticated")
    app = _build_app(
        settings,
        {uid: UserProfileRecord(user_id=uid, role="risk_analyst", account_status="active")},
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Missing bearer token
        resp_missing = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Analyze customer risk"},
        )
        assert resp_missing.status_code == 401
        assert resp_missing.json()["error_code"] == "missing_bearer_token"

        # Invalid audience
        bad_aud = _mint_token(user_id=uid, aud="wrong-audience")
        resp_aud = await client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": f"Bearer {bad_aud}"},
            json={"query": "Analyze customer risk"},
        )
        assert resp_aud.status_code == 401
        assert resp_aud.json()["error_code"] == "invalid_audience"

        # Expired token
        expired = _mint_token(user_id=uid, exp_offset=-60)
        resp_exp = await client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": f"Bearer {expired}"},
            json={"query": "Analyze customer risk"},
        )
        assert resp_exp.status_code == 401
        assert resp_exp.json()["error_code"] == "token_expired"

        # Invalid signature
        bad_sig = _mint_token(user_id=uid, secret=_WRONG_SECRET)
        resp_sig = await client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": f"Bearer {bad_sig}"},
            json={"query": "Analyze customer risk"},
        )
        assert resp_sig.status_code == 401
        assert resp_sig.json()["error_code"] == "invalid_signature"


@pytest.mark.asyncio
async def test_valid_authorized_identity_succeeds_and_unauthorized_role_denied() -> None:
    analyst_id = uuid4()
    customer_id = uuid4()
    settings = _make_settings(audience="authenticated")
    app = _build_app(
        settings,
        {
            analyst_id: UserProfileRecord(
                user_id=analyst_id, role="business_analyst", account_status="active"
            ),
            customer_id: UserProfileRecord(
                user_id=customer_id, role="customer", account_status="active"
            ),
        },
    )
    analyst_token = _mint_token(user_id=analyst_id)
    customer_token = _mint_token(user_id=customer_id)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Authorized role reaches task endpoint
        ok_resp = await client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": f"Bearer {analyst_token}"},
            json={"query": "Summarize recent fraud alerts"},
        )
        assert ok_resp.status_code == 202
        assert ok_resp.json()["status"] == "queued"

        # Unauthorized role (customer) is rejected fail-closed
        deny_resp = await client.post(
            "/api/v1/agent/tasks",
            headers={"Authorization": f"Bearer {customer_token}"},
            json={"query": "Summarize recent fraud alerts"},
        )
        assert deny_resp.status_code == 403
