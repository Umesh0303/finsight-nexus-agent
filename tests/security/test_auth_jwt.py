"""Tests for cryptographic Supabase JWT authentication."""

import time
from typing import Any
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr
from src.api.exceptions import AuthenticationError
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier

TEST_SECRET = "test-only-hs256-signing-key-32-bytes-minimum"
TEST_ISSUER = "https://example.supabase.co/auth/v1"
TEST_AUDIENCE = "authenticated"


def _make_settings(
    *, secret: str = TEST_SECRET, audience: str = TEST_AUDIENCE
) -> Settings:
    return Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(secret),
        supabase_jwt_issuer=TEST_ISSUER,
        supabase_jwt_audience=audience,
        supabase_allowed_jwt_algorithms=["HS256", "RS256"],
    )


def _mint_hs256(
    *,
    sub: str | None = None,
    iss: str = TEST_ISSUER,
    aud: str | None = TEST_AUDIENCE,
    exp_offset: int = 300,
    nbf_offset: int | None = None,
    secret: str = TEST_SECRET,
) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {"iss": iss, "exp": now + exp_offset}
    if aud is not None:
        payload["aud"] = aud
    if sub is not None:
        payload["sub"] = sub
    if nbf_offset is not None:
        payload["nbf"] = now + nbf_offset
    return jwt.encode(payload, secret, algorithm="HS256")


def test_valid_hs256_jwt_succeeds() -> None:
    uid = uuid4()
    verifier = SupabaseJWTVerifier(_make_settings())
    claims = verifier.verify(_mint_hs256(sub=str(uid)))
    assert claims.user_id == uid
    assert claims.issuer == TEST_ISSUER
    assert claims.algorithm == "HS256"


def test_missing_configured_audience_rejects_authentication() -> None:
    verifier = SupabaseJWTVerifier(_make_settings(audience=""))
    with pytest.raises(AuthenticationError) as exc_info:
        verifier.verify(_mint_hs256(sub=str(uuid4())))
    assert exc_info.value.error_code == "auth_not_configured"


def test_missing_jwks_configuration_rejects_asymmetric_jwt() -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = jwt.encode(
        {
            "sub": str(uuid4()),
            "iss": TEST_ISSUER,
            "aud": TEST_AUDIENCE,
            "exp": int(time.time()) + 300,
        },
        private_key,
        algorithm="RS256",
    )
    settings = Settings(
        _env_file=None,
        supabase_jwt_issuer=TEST_ISSUER,
        supabase_jwt_audience=TEST_AUDIENCE,
        supabase_allowed_jwt_algorithms=["RS256"],
    )

    with pytest.raises(AuthenticationError) as exc_info:
        SupabaseJWTVerifier(settings).verify(token)

    assert exc_info.value.error_code == "auth_not_configured"
    assert exc_info.value.message == "JWT verification is not configured."


def test_token_missing_audience_is_rejected() -> None:
    verifier = SupabaseJWTVerifier(_make_settings())
    with pytest.raises(AuthenticationError) as exc_info:
        verifier.verify(_mint_hs256(sub=str(uuid4()), aud=None))
    assert exc_info.value.error_code == "invalid_audience"


def test_valid_rs256_jwks_jwt_succeeds() -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    uid = uuid4()

    class _FakeSigningKey:
        key = public_key

    class _FakeJWKClient:
        def get_signing_key_from_jwt(self, token: str) -> Any:
            _ = token
            return _FakeSigningKey()

    now = int(time.time())
    token = jwt.encode(
        {"sub": str(uid), "iss": TEST_ISSUER, "aud": TEST_AUDIENCE, "exp": now + 300},
        private_key,
        algorithm="RS256",
    )
    verifier = SupabaseJWTVerifier(_make_settings(), jwk_client=_FakeJWKClient())
    claims = verifier.verify(token)
    assert claims.user_id == uid
    assert claims.algorithm == "RS256"


@pytest.mark.parametrize(
    ("token_fn", "expected_code"),
    [
        (lambda: "", "missing_token"),
        (lambda: "not-a-jwt", "malformed_token"),
        (
            lambda: _mint_hs256(sub=str(uuid4()), secret="wrong-secret-key-value-32-bytes!"),
            "invalid_signature",
        ),
        (lambda: _mint_hs256(sub=str(uuid4()), exp_offset=-60), "token_expired"),
        (lambda: _mint_hs256(sub=str(uuid4()), nbf_offset=600), "token_not_yet_valid"),
        (lambda: _mint_hs256(sub=str(uuid4()), iss="https://evil.example"), "invalid_issuer"),
        (lambda: _mint_hs256(sub=str(uuid4()), aud="wrong-aud"), "invalid_audience"),
        (lambda: _mint_hs256(sub="not-a-uuid"), "invalid_subject"),
    ],
)
def test_invalid_jwts_are_rejected(token_fn: Any, expected_code: str) -> None:
    verifier = SupabaseJWTVerifier(_make_settings())
    with pytest.raises(AuthenticationError) as exc_info:
        verifier.verify(token_fn())
    assert exc_info.value.error_code == expected_code


def test_unsigned_none_algorithm_jwt_is_rejected() -> None:
    verifier = SupabaseJWTVerifier(_make_settings())
    unsigned = jwt.encode(
        {
            "sub": str(uuid4()),
            "iss": TEST_ISSUER,
            "aud": TEST_AUDIENCE,
            "exp": int(time.time()) + 300,
        },
        key=None,
        algorithm="none",
    )
    with pytest.raises(AuthenticationError) as exc_info:
        verifier.verify(unsigned)
    assert exc_info.value.error_code == "invalid_jwt_algorithm"
