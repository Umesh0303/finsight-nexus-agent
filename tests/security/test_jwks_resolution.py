"""Offline tests for safe JWKS resolution diagnostics and rotation behavior."""

import base64
import json
import time
import urllib.request
from typing import Any
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError, PyJWKSetError
from pydantic import SecretStr
from src.api.exceptions import AuthenticationError
from src.config.settings import Settings
from src.identity import jwt_verifier
from src.identity.jwt_verifier import (
    SupabaseJWTVerifier,
    _DiagnosticPyJWKClient,
)

_TEST_ISSUER = "https://synthetic-project.supabase.co/auth/v1"
_TEST_AUDIENCE = "authenticated"


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        supabase_url="https://synthetic-project.supabase.co",
        supabase_jwt_issuer=_TEST_ISSUER,
        supabase_jwt_audience=_TEST_AUDIENCE,
        supabase_jwt_secret=SecretStr("synthetic-secret-not-for-real-use"),
        supabase_allowed_jwt_algorithms=["RS256", "HS256"],
    )


def _encode_integer(value: int) -> str:
    length = max(1, (value.bit_length() + 7) // 8)
    encoded = base64.urlsafe_b64encode(value.to_bytes(length, "big"))
    return encoded.rstrip(b"=").decode("ascii")


def _rsa_key_pair_and_jwk(kid: str) -> tuple[Any, dict[str, str]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = private_key.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "use": "sig",
        "kid": kid,
        "alg": "RS256",
        "n": _encode_integer(numbers.n),
        "e": _encode_integer(numbers.e),
    }
    return private_key, jwk


def _mint_rs256(private_key: Any, *, kid: str, user_id: str | None = None) -> str:
    return jwt.encode(
        {
            "sub": user_id or str(uuid4()),
            "iss": _TEST_ISSUER,
            "aud": _TEST_AUDIENCE,
            "exp": int(time.time()) + 300,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": kid},
    )


def _client(**overrides: Any) -> _DiagnosticPyJWKClient:
    return _DiagnosticPyJWKClient(
        "https://synthetic-project.invalid/jwks",
        cache_keys=False,
        lifespan=300,
        cooldown_duration=0,
        **overrides,
    )


def _mock_jwks_response(
    monkeypatch: pytest.MonkeyPatch,
    payload: Any,
) -> None:
    monkeypatch.setattr(
        _DiagnosticPyJWKClient,
        "_fetch_jwks_response",
        lambda _self: (payload, 200),
    )


def test_rs256_key_resolution_logs_only_safe_matching_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_key, jwk = _rsa_key_pair_and_jwk("synthetic-key-id")
    _mock_jwks_response(monkeypatch, {"keys": [jwk]})
    info = Mock()
    monkeypatch.setattr(jwt_verifier.logger, "info", info)
    client = _client()
    verifier = SupabaseJWTVerifier(_settings(), jwk_client=client)
    user_id = uuid4()
    token = _mint_rs256(private_key, kid="synthetic-key-id", user_id=str(user_id))

    claims = verifier.verify(token)

    assert claims.user_id == user_id
    status, key_count, kid_matches = client.diagnostic_snapshot("synthetic-key-id")
    assert (status, key_count, kid_matches) == (200, 1, True)
    fields = info.call_args.kwargs
    assert fields["algorithm"] == "RS256"
    assert fields["key_compatible"] is True
    assert fields["kid_matches_returned_key"] is True
    assert "synthetic-key-id" not in repr(fields)


def test_unknown_kid_is_rejected_and_reports_no_raw_key_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, known_jwk = _rsa_key_pair_and_jwk("known-key-id")
    unknown_private, _ = _rsa_key_pair_and_jwk("unknown-key-id")
    _mock_jwks_response(monkeypatch, {"keys": [known_jwk]})
    warning = Mock()
    monkeypatch.setattr(jwt_verifier.logger, "warning", warning)
    client = _client()
    verifier = SupabaseJWTVerifier(_settings(), jwk_client=client)
    token = _mint_rs256(unknown_private, kid="unknown-key-id")

    with pytest.raises(AuthenticationError) as exc_info:
        verifier.verify(token)

    assert exc_info.value.error_code == "invalid_jwt_signature"
    status, key_count, kid_matches = client.diagnostic_snapshot("unknown-key-id")
    assert (status, key_count, kid_matches) == (200, 1, False)
    fields = warning.call_args.kwargs
    assert fields["kid_matches_returned_key"] is False
    assert fields["error_category"] == "kid_not_found"
    assert "unknown-key-id" not in repr(fields)


def test_jwks_key_rotation_refreshes_cached_key_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, first_jwk = _rsa_key_pair_and_jwk("old-key-id")
    _, rotated_jwk = _rsa_key_pair_and_jwk("rotated-key-id")
    responses = [{"keys": [first_jwk]}, {"keys": [rotated_jwk]}]
    fetches = 0

    def fetch_next(
        _self: _DiagnosticPyJWKClient,
    ) -> tuple[dict[str, list[dict[str, str]]], int]:
        nonlocal fetches
        response = responses[min(fetches, len(responses) - 1)]
        fetches += 1
        return response, 200

    monkeypatch.setattr(_DiagnosticPyJWKClient, "_fetch_jwks_response", fetch_next)
    client = _client()

    assert client.get_signing_key("old-key-id").key_id == "old-key-id"
    assert client.get_signing_key("rotated-key-id").key_id == "rotated-key-id"
    assert fetches == 2
    assert client.diagnostic_snapshot("rotated-key-id") == (200, 1, True)


@pytest.mark.parametrize(
    ("payload", "expected_count"),
    [
        ({"keys": []}, 0),
        ([], None),
        ({"keys": "not-a-list"}, None),
    ],
)
def test_empty_or_malformed_jwks_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    payload: Any,
    expected_count: int | None,
) -> None:
    _mock_jwks_response(monkeypatch, payload)
    client = _client()

    with pytest.raises((PyJWKClientError, PyJWKSetError)):
        client.get_signing_keys()

    status, key_count, kid_matches = client.diagnostic_snapshot("requested-key-id")
    assert status == 200
    assert key_count == expected_count
    if expected_count == 0:
        assert kid_matches is False
    else:
        assert kid_matches is None


def test_jwks_endpoint_unavailable_is_classified_without_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_fetch(_self: _DiagnosticPyJWKClient) -> Any:
        raise PyJWKClientConnectionError("synthetic connection failure") from URLError(
            "synthetic network failure"
        )

    monkeypatch.setattr(_DiagnosticPyJWKClient, "_fetch_jwks_response", fail_fetch)
    client = _client()
    private_key, _ = _rsa_key_pair_and_jwk("unavailable-key-id")
    token = _mint_rs256(private_key, kid="unavailable-key-id")
    warning = Mock()
    monkeypatch.setattr(jwt_verifier.logger, "warning", warning)
    verifier = SupabaseJWTVerifier(_settings(), jwk_client=client)

    with pytest.raises(AuthenticationError) as exc_info:
        verifier.verify(token)

    assert exc_info.value.error_code == "invalid_jwt_signature"
    status, key_count, kid_matches = client.diagnostic_snapshot("requested-key-id")
    assert (status, key_count, kid_matches) == (None, None, None)
    fields = warning.call_args.kwargs
    assert fields["error_category"] == "jwks_unavailable"
    assert fields["jwks_http_status"] is None
    assert fields["jwks_key_count"] is None
    assert fields["kid_fingerprint"] is not None


def test_http_jwks_error_reports_status_without_exception_text() -> None:
    http_error = HTTPError("", 503, "synthetic failure", None, None)
    connection_error = PyJWKClientConnectionError("synthetic fetch failure")
    connection_error.__cause__ = http_error

    assert jwt_verifier._jwks_http_status(connection_error) == 503
    assert (
        jwt_verifier._jwks_error_category(
            connection_error,
            kid_matches=None,
            key_count=None,
        )
        == "jwks_http_error"
    )


def test_http_response_status_is_retained_when_json_is_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class MalformedResponse:
        def __enter__(self) -> Any:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def getcode(self) -> int:
            return 200

        def read(self) -> bytes:
            return b"{malformed"

    class Opener:
        def open(self, *_args: Any, **_kwargs: Any) -> MalformedResponse:
            return MalformedResponse()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: Opener())
    client = _client()

    with pytest.raises(json.JSONDecodeError):
        client.fetch_data()

    assert client.diagnostic_snapshot(None) == (200, None, None)


def test_http_error_status_is_retained_by_actual_jwks_fetch_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Opener:
        def open(self, *_args: Any, **_kwargs: Any) -> Any:
            raise HTTPError("", 503, "synthetic", None, None)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: Opener())
    client = _client()

    with pytest.raises(PyJWKClientConnectionError):
        client.fetch_data()

    assert client.diagnostic_snapshot(None) == (503, None, None)
