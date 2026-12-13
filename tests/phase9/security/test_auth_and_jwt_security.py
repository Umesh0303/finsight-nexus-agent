"""Phase 9 Step 2 (Section 1): Authentication and JWT Security Tests."""

from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.api.exceptions import AppError, AuthenticationError, AuthorizationError
from src.audit.models import AuditEventType
from src.audit.service import AuditService, InMemoryAuditRepository
from src.config.settings import Settings
from src.data_access.supabase_repo import SupabasePostgRESTRepository, SupabaseProfileStore
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import UserProfileRecord
from src.identity.resolver import IdentityService
from src.main import create_app
from tests.phase9.security.conftest import (
    _TEST_ISSUER,
    InMemoryProfileStore,
    make_hs256_jwt,
)


class _FailingJWKClient:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def get_signing_key_from_jwt(self, token: str) -> Any:
        _ = token
        raise self._exc


class TestJWTSecurity:
    @pytest.mark.parametrize(
        "token",
        ["", "   ", "not-a-jwt", "a.b", "a.b.c.d", "invalid_header.eyJzdWIiOiIxIn0.sig"],
    )
    def test_missing_and_malformed_jwts_fail_closed(
        self, sec_settings: Settings, token: str
    ) -> None:
        verifier = SupabaseJWTVerifier(sec_settings)
        with pytest.raises(AuthenticationError) as exc_info:
            verifier.verify(token)
        assert exc_info.value.error_code in {"missing_token", "malformed_token"}

    def test_alg_none_and_unsupported_algorithm_rejected(self, sec_settings: Settings) -> None:
        verifier = SupabaseJWTVerifier(sec_settings)
        none_token = jwt.encode(
            {"sub": str(uuid4()), "iss": _TEST_ISSUER, "aud": "authenticated", "exp": 9999999999},
            key="",
            algorithm="none",
        )
        with pytest.raises(AuthenticationError) as exc_none:
            verifier.verify(none_token)
        assert exc_none.value.error_code == "invalid_jwt_algorithm"

        restricted_settings = sec_settings.model_copy(
            update={"supabase_allowed_jwt_algorithms": ["RS256"]}
        )
        hs_token = make_hs256_jwt(sub=str(uuid4()))
        with pytest.raises(AuthenticationError) as exc_alg:
            SupabaseJWTVerifier(restricted_settings).verify(hs_token)
        assert exc_alg.value.error_code == "invalid_jwt_algorithm"

    def test_invalid_signature_expired_and_immature_tokens_rejected(
        self, sec_settings: Settings
    ) -> None:
        verifier = SupabaseJWTVerifier(sec_settings)
        sub = str(uuid4())

        wrong_sig = make_hs256_jwt(sub=sub, secret="wrong-secret-key-0000000000000000")
        with pytest.raises(AuthenticationError) as exc_sig:
            verifier.verify(wrong_sig)
        assert exc_sig.value.error_code == "invalid_signature"

        expired = make_hs256_jwt(sub=sub, exp_delta=timedelta(minutes=-5))
        with pytest.raises(AuthenticationError) as exc_exp:
            verifier.verify(expired)
        assert exc_exp.value.error_code == "token_expired"

        immature = make_hs256_jwt(sub=sub, nbf_delta=timedelta(minutes=10))
        with pytest.raises(AuthenticationError) as exc_nbf:
            verifier.verify(immature)
        assert exc_nbf.value.error_code == "token_not_yet_valid"

    def test_invalid_issuer_audience_and_subject_rejected(
        self, sec_settings: Settings
    ) -> None:
        verifier = SupabaseJWTVerifier(sec_settings)
        sub = str(uuid4())

        bad_iss = make_hs256_jwt(sub=sub, iss="https://evil.example.com/auth/v1")
        with pytest.raises(AuthenticationError) as exc_iss:
            verifier.verify(bad_iss)
        assert exc_iss.value.error_code == "invalid_issuer"

        bad_aud = make_hs256_jwt(sub=sub, aud="service_role")
        with pytest.raises(AuthenticationError) as exc_aud:
            verifier.verify(bad_aud)
        assert exc_aud.value.error_code == "invalid_audience"

        missing_sub = make_hs256_jwt(sub=None)
        with pytest.raises(AuthenticationError):
            verifier.verify(missing_sub)

        non_uuid_sub = make_hs256_jwt(sub="not-a-uuid")
        with pytest.raises(AuthenticationError):
            verifier.verify(non_uuid_sub)

    def test_jwks_lookup_failure_and_timeout_fail_closed(self, sec_settings: Settings) -> None:
        rs_header = jwt.utils.base64url_encode(b'{"alg":"RS256","typ":"JWT","kid":"k1"}').decode()
        rs_payload = jwt.utils.base64url_encode(
            b'{"sub":"00000000-0000-0000-0000-000000000001"}'
        ).decode()
        fake_rs_token = f"{rs_header}.{rs_payload}.fakesig"

        for exc in (TimeoutError("jwks timeout"), RuntimeError("jwks 503")):
            verifier = SupabaseJWTVerifier(sec_settings, jwk_client=_FailingJWKClient(exc))
            with pytest.raises(AuthenticationError) as exc_info:
                verifier.verify(fake_rs_token)
            assert exc_info.value.error_code == "invalid_jwt_signature"


class TestIdentityAndHTTPAuthBypass:
    @pytest.mark.asyncio
    async def test_missing_profile_inactive_account_and_unassigned_role_denied(
        self,
        sec_settings: Settings,
        audit_service_pair: tuple[InMemoryAuditRepository, AuditService],
    ) -> None:
        audit_repo, audit_svc = audit_service_pair
        verifier = SupabaseJWTVerifier(sec_settings)

        missing_uid = uuid4()
        inactive_uid = uuid4()
        unassigned_uid = uuid4()
        store = InMemoryProfileStore(
            {
                inactive_uid: UserProfileRecord(
                    user_id=inactive_uid, role="risk_analyst", account_status="suspended"
                ),
                unassigned_uid: UserProfileRecord(
                    user_id=unassigned_uid, role="unassigned", account_status="active"
                ),
            }
        )
        svc = IdentityService(
            settings=sec_settings,
            jwt_verifier=verifier,
            profile_store=store,
            audit_service=audit_svc,
        )

        # Missing profile
        with pytest.raises(AuthorizationError) as exc_miss:
            await svc.resolve_identity(
                token=make_hs256_jwt(sub=str(missing_uid)), request_id="req-miss"
            )
        assert exc_miss.value.error_code == "profile_not_found"

        # Inactive account
        with pytest.raises(AuthorizationError) as exc_inact:
            await svc.resolve_identity(
                token=make_hs256_jwt(sub=str(inactive_uid)), request_id="req-inact"
            )
        assert exc_inact.value.error_code == "account_inactive"

        # Unassigned role is denied fail-closed at IdentityService
        with pytest.raises(AuthorizationError) as exc_unassigned:
            await svc.resolve_identity(
                token=make_hs256_jwt(sub=str(unassigned_uid)), request_id="req-unassigned"
            )
        assert exc_unassigned.value.error_code == "role_unassigned_denied"

        events = await audit_repo.query_events(limit=20)
        assert any(e.event_type == AuditEventType.IDENTITY_DENIED.value for e in events)

    @pytest.mark.asyncio
    async def test_supabase_profile_store_timeout_fails_closed(
        self, sec_settings: Settings
    ) -> None:
        def _timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("profile lookup timed out", request=request)

        settings_with_anon = sec_settings.model_copy(
            update={"supabase_anon_key": SecretStr("synthetic-anon-key")}
        )
        transport = httpx.MockTransport(_timeout_handler)
        async with httpx.AsyncClient(transport=transport) as client:
            repo = SupabasePostgRESTRepository(settings=settings_with_anon, http_client=client)
            store = SupabaseProfileStore(repository=repo)
            with pytest.raises((AppError, httpx.ReadTimeout)):
                await store.get_user_profile(user_id=uuid4(), user_jwt="synthetic-jwt")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"Authorization": "Basic abcdef"},
            {"Authorization": "Bearer "},
            {"Authorization": "Bearer invalid.jwt.token"},
        ],
    )
    async def test_http_endpoints_reject_missing_or_invalid_bearer_auth(
        self, sec_settings: Settings, headers: dict[str, str]
    ) -> None:
        app = create_app(settings=sec_settings)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp_task = await client.post(
                "/api/v1/agent/tasks",
                json={"query": "Show customer summary"},
                headers=headers,
            )
            assert resp_task.status_code == 401
            resp_action = await client.get(
                f"/api/v1/agent/actions/{uuid4()}",
                headers=headers,
            )
            assert resp_action.status_code == 401
            # Never leak internal details or stack traces
            assert "Traceback" not in resp_task.text
            assert SimpleNamespace(status=resp_task.status_code).status == 401
