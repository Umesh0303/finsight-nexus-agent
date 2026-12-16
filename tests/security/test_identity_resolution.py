"""Tests for trusted server-side identity and role resolution."""

import time
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from pydantic import SecretStr
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import DashboardRole, DataScope, UserProfileRecord
from src.identity.resolver import IdentityService

TEST_SECRET = "test-only-hs256-signing-key-32-bytes-minimum"
TEST_ISSUER = "https://example.supabase.co/auth/v1"


class _FakeProfileStore:
    def __init__(self, profiles: dict[UUID, UserProfileRecord]) -> None:
        self._profiles = profiles

    async def get_user_profile(self, *, user_id: UUID, user_jwt: str) -> UserProfileRecord | None:
        _ = user_jwt
        return self._profiles.get(user_id)


def _make_service(profiles: dict[UUID, UserProfileRecord]) -> tuple[IdentityService, Settings]:
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(TEST_SECRET),
        supabase_jwt_issuer=TEST_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_FakeProfileStore(profiles),
        audit_service=AuditService(),
    )
    return service, settings


def _mint_token(user_id: UUID, extra_claims: dict[str, Any] | None = None) -> str:
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "iss": TEST_ISSUER,
        "aud": "authenticated",
        "exp": int(time.time()) + 300,
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, TEST_SECRET, algorithm="HS256")


@pytest.mark.parametrize(
    ("role_str", "expected_role", "expected_scope"),
    [
        ("admin", DashboardRole.ADMIN, DataScope.ADMIN_SCOPE),
        ("risk_analyst", DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
        ("business_analyst", DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE),
    ],
)
async def test_valid_roles_resolve_trusted_identity(
    role_str: str, expected_role: DashboardRole, expected_scope: DataScope
) -> None:
    uid = uuid4()
    service, _ = _make_service(
        {uid: UserProfileRecord(user_id=uid, role=role_str, account_status="active")}
    )
    # Even if JWT has tampered/client role claim, server-side profile wins
    token = _mint_token(uid, extra_claims={"role": "admin"})
    ctx = await service.resolve_identity(token=token, request_id="req-1")
    assert ctx.user_id == uid
    assert ctx.role == expected_role
    assert ctx.authorized_scope == expected_scope


@pytest.mark.parametrize(
    ("profile", "expected_code"),
    [
        (None, "profile_not_found"),
        (
            UserProfileRecord(user_id=uuid4(), role="unassigned", account_status="active"),
            "role_unassigned_denied",
        ),
        (
            UserProfileRecord(user_id=uuid4(), role="customer", account_status="active"),
            "role_customer_denied",
        ),
        (
            UserProfileRecord(user_id=uuid4(), role="admin", account_status="disabled"),
            "account_inactive",
        ),
        (
            UserProfileRecord(user_id=uuid4(), role="admin", account_status="suspended"),
            "account_inactive",
        ),
        (
            UserProfileRecord(user_id=uuid4(), role="superuser", account_status="active"),
            "unknown_role",
        ),
    ],
)
async def test_unauthorized_profiles_are_denied(
    profile: UserProfileRecord | None, expected_code: str
) -> None:
    uid = profile.user_id if profile is not None else uuid4()
    profiles = {uid: profile} if profile is not None else {}
    service, _ = _make_service(profiles)
    with pytest.raises(AuthorizationError) as exc_info:
        await service.resolve_identity(token=_mint_token(uid), request_id="req-2")
    assert exc_info.value.error_code == expected_code


async def test_profile_returned_for_a_different_identity_is_denied() -> None:
    requested_user_id = uuid4()
    other_user_id = uuid4()
    service, _ = _make_service(
        {
            requested_user_id: UserProfileRecord(
                user_id=other_user_id,
                role="risk_analyst",
                account_status="active",
            )
        }
    )

    with pytest.raises(AuthorizationError) as exc_info:
        await service.resolve_identity(
            token=_mint_token(requested_user_id),
            request_id="req-profile-mismatch",
        )
    assert exc_info.value.error_code == "profile_identity_mismatch"
