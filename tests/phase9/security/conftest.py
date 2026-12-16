"""Shared deterministic synthetic fixtures for Phase 9 security tests."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from pydantic import SecretStr
from src.audit.service import AuditService, InMemoryAuditRepository
from src.config.settings import Settings
from src.identity.models import DashboardRole, DataScope, IdentityContext, UserProfileRecord

_TEST_JWT_SECRET = "phase9-synthetic-hs256-test-secret-key-32bytes"  # noqa: S105
_TEST_SUPABASE_URL = "https://synthetic-project.supabase.co"
_TEST_ISSUER = f"{_TEST_SUPABASE_URL}/auth/v1"
_TEST_AUDIENCE = "authenticated"


@pytest.fixture
def sec_settings() -> Settings:
    """Isolated deterministic settings for Phase 9 security tests."""
    return Settings(
        _env_file=None,
        environment="development",
        debug=False,
        log_level="INFO",
        log_json=True,
        supabase_url=_TEST_SUPABASE_URL,
        supabase_jwt_secret=SecretStr(_TEST_JWT_SECRET),
        supabase_jwt_audience=_TEST_AUDIENCE,
        supabase_jwt_issuer=_TEST_ISSUER,
        supabase_allowed_jwt_algorithms=["HS256", "RS256", "ES256"],
        supabase_active_account_statuses=["active"],
    )


def make_hs256_jwt(
    *,
    sub: str | None = None,
    iss: str | None = _TEST_ISSUER,
    aud: str | None = _TEST_AUDIENCE,
    exp_delta: timedelta = timedelta(minutes=15),
    nbf_delta: timedelta | None = None,
    secret: str = _TEST_JWT_SECRET,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    """Mint a deterministic HS256 JWT for local security tests."""
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "exp": int((now + exp_delta).timestamp()),
        "iat": int(now.timestamp()),
    }
    if sub is not None:
        payload["sub"] = sub
    if iss is not None:
        payload["iss"] = iss
    if aud is not None:
        payload["aud"] = aud
    if nbf_delta is not None:
        payload["nbf"] = int((now + nbf_delta).timestamp())
    if extra_claims:
        payload.update(extra_claims)
    return str(jwt.encode(payload, secret, algorithm="HS256"))


def make_identity(
    role: DashboardRole = DashboardRole.RISK_ANALYST,
    scope: DataScope = DataScope.RISK_SCOPE,
    account_status: str = "active",
    user_id: UUID | None = None,
) -> IdentityContext:
    """Construct a trusted synthetic IdentityContext."""
    return IdentityContext(
        user_id=user_id or uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-phase9-sec-001",
        authorized_scope=scope,
    )


class InMemoryProfileStore:
    """Deterministic ProfileStore stub for identity resolution tests."""

    def __init__(self, profiles: dict[UUID, UserProfileRecord] | None = None) -> None:
        self._profiles = profiles or {}

    async def get_user_profile(
        self, *, user_id: UUID, user_jwt: str
    ) -> UserProfileRecord | None:
        _ = user_jwt
        return self._profiles.get(user_id)


@pytest.fixture
def audit_service_pair() -> tuple[InMemoryAuditRepository, AuditService]:
    """Fresh in-memory audit repository and AuditService."""
    repo = InMemoryAuditRepository()
    return repo, AuditService(repository=repo)
