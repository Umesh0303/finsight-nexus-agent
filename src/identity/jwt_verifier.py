"""Cryptographic Supabase JWT verification (JWKS RS256/ES256 and HS256)."""

import hashlib
import http.client
import json
import socket
import ssl
import threading
import time
import urllib.request
from collections.abc import Iterator
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from uuid import UUID

import jwt
from jwt import PyJWKClient, PyJWTError
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError

from src.api.exceptions import AuthenticationError
from src.config.logging import get_logger
from src.config.settings import Settings
from src.identity.models import VerifiedTokenClaims

logger = get_logger(__name__)


class JWKProvider(Protocol):
    """Protocol for retrieving signing keys from a JWKS endpoint."""

    def get_signing_key_from_jwt(self, token: str) -> Any: ...


def _kid_fingerprint(kid: object) -> str | None:
    if not isinstance(kid, str) or not kid:
        return None
    return hashlib.sha256(kid.encode("utf-8")).hexdigest()


def _kid_fingerprint_prefix(kid: object) -> str | None:
    fingerprint = _kid_fingerprint(kid)
    return fingerprint[:12] if fingerprint is not None else None


def _exception_chain(exc: BaseException) -> Iterator[BaseException]:
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _jwks_http_status(exc: BaseException) -> int | None:
    return next(
        (cause.code for cause in _exception_chain(exc) if isinstance(cause, HTTPError)),
        None,
    )


def _jwks_error_category(
    exc: BaseException,
    *,
    kid_matches: bool | None,
    key_count: int | None,
) -> str:
    causes = tuple(_exception_chain(exc))
    if any(isinstance(cause, json.JSONDecodeError) for cause in causes):
        return "malformed_jwks"
    if isinstance(exc, PyJWKClientConnectionError):
        if _jwks_http_status(exc) is not None:
            return "jwks_http_error"
        if any(isinstance(cause, (TimeoutError, socket.timeout)) for cause in causes):
            return "jwks_timeout"
        if any(
            isinstance(cause, ssl.SSLError)
            or (
                isinstance(cause, URLError)
                and isinstance(cause.reason, ssl.SSLError)
            )
            for cause in causes
        ):
            return "jwks_tls_error"
        return "jwks_unavailable"
    if isinstance(exc, PyJWKClientError):
        if key_count == 0:
            return "invalid_or_empty_jwks"
        return "kid_not_found" if kid_matches is False else "invalid_jwks"
    return "key_resolution_error"


class _DiagnosticPyJWKClient(PyJWKClient):
    """PyJWT JWKS client that retains only safe metadata about the last fetch."""

    def __init__(
        self,
        uri: str,
        *,
        cache_keys: bool = False,
        max_cached_keys: int = 16,
        cache_jwk_set: bool = True,
        lifespan: float = 300,
        headers: dict[str, Any] | None = None,
        timeout: float = 30,
        ssl_context: ssl.SSLContext | None = None,
        cooldown_duration: float = 30,
    ) -> None:
        self._diagnostic_lock = threading.Lock()
        self._last_http_status: int | None = None
        self._last_key_count: int | None = None
        self._last_kid_fingerprints: frozenset[str] | None = None
        super().__init__(
            uri,
            cache_keys=cache_keys,
            max_cached_keys=max_cached_keys,
            cache_jwk_set=cache_jwk_set,
            lifespan=lifespan,
            headers=headers,
            timeout=timeout,
            ssl_context=ssl_context,
            cooldown_duration=cooldown_duration,
        )

    def fetch_data(self) -> Any:
        with self._diagnostic_lock:
            self._last_http_status = None
            self._last_key_count = None
            self._last_kid_fingerprints = None
        try:
            data, status = self._fetch_jwks_response()
            jwk_set = self._as_jwk_set_payload(data)
        except Exception as exc:
            with self._diagnostic_lock:
                status = _jwks_http_status(exc) or self._last_http_status
                if (
                    status is None
                    and isinstance(exc, PyJWKClientError)
                    and not isinstance(exc, PyJWKClientConnectionError)
                ):
                    status = 200
                self._last_http_status = status
                self._last_key_count = None
                self._last_kid_fingerprints = None
            raise

        keys = jwk_set.get("keys")
        fingerprints = (
            frozenset(
                fingerprint
                for key in keys
                if isinstance(key, dict)
                if (fingerprint := _kid_fingerprint(key.get("kid"))) is not None
            )
            if isinstance(keys, list)
            else None
        )
        with self._diagnostic_lock:
            self._last_http_status = status
            self._last_key_count = len(keys) if isinstance(keys, list) else None
            self._last_kid_fingerprints = fingerprints
        if self.jwk_set_cache is not None:
            self.jwk_set_cache.put(jwk_set)
        self._last_successful_fetch = time.monotonic()
        return jwk_set

    def _fetch_jwks_response(self) -> tuple[Any, int | None]:
        if urlsplit(self.uri).scheme != "https":
            raise ValueError("JWKS endpoint must use HTTPS.")
        # urllib is used here to retain the HTTP status without logging response data.
        request = urllib.request.Request(url=self.uri, headers=self.headers)  # noqa: S310
        handlers: list[Any] = [_NoRedirectHandler()]
        if self.ssl_context is not None:
            handlers.append(urllib.request.HTTPSHandler(context=self.ssl_context))
        opener = urllib.request.build_opener(*handlers)
        try:
            with opener.open(request, timeout=self.timeout) as response:
                status = response.getcode()
                with self._diagnostic_lock:
                    self._last_http_status = status
                return json.load(response), status
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException) as exc:
            if isinstance(exc, HTTPError):
                with self._diagnostic_lock:
                    self._last_http_status = exc.code
                exc.close()
            raise PyJWKClientConnectionError(
                f'Fail to fetch data from the url, err: "{exc}"'
            ) from exc

    def diagnostic_snapshot(self, kid: object) -> tuple[int | None, int | None, bool | None]:
        """Return response status, returned key count, and a privacy-safe kid match."""
        fingerprint = _kid_fingerprint(kid)
        with self._diagnostic_lock:
            key_fingerprints = self._last_kid_fingerprints
            kid_matches = (
                fingerprint in key_fingerprints
                if key_fingerprints is not None and fingerprint is not None
                else (False if key_fingerprints is not None else None)
            )
            return self._last_http_status, self._last_key_count, kid_matches


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


def _key_compatibility(
    signing_key: Any, algorithm: str
) -> tuple[str | None, str | None, bool | None]:
    key_type = getattr(signing_key, "key_type", None)
    key_algorithm = getattr(signing_key, "algorithm_name", None)
    if key_type is None or key_algorithm is None:
        return key_type, key_algorithm, None
    expected_type = (
        "RSA"
        if algorithm.startswith(("RS", "PS"))
        else "EC"
        if algorithm.startswith("ES")
        else "oct"
        if algorithm.startswith("HS")
        else None
    )
    compatible = bool(
        expected_type is not None
        and key_type == expected_type
        and key_algorithm == algorithm
    )
    return key_type, key_algorithm, compatible


class SupabaseJWTVerifier:
    """Verifies Supabase-issued bearer JWTs cryptographically (fail-closed)."""

    def __init__(
        self,
        settings: Settings,
        *,
        jwk_client: JWKProvider | None = None,
    ) -> None:
        self._settings = settings
        self._jwk_client = jwk_client

    def _get_jwk_client(self) -> JWKProvider:
        if self._jwk_client is not None:
            return self._jwk_client
        jwks_url = self._settings.resolved_jwks_url()
        if not jwks_url:
            raise AuthenticationError(
                "JWT verification is not configured.",
                error_code="auth_not_configured",
            )
        self._jwk_client = _DiagnosticPyJWKClient(
            jwks_url,
            cache_keys=True,
            lifespan=self._settings.supabase_jwks_cache_ttl_seconds,
        )
        return self._jwk_client

    def verify(self, token: str) -> VerifiedTokenClaims:
        """Cryptographically verify a bearer JWT and return validated claims."""
        if not token or not token.strip():
            raise AuthenticationError("Missing bearer token.", error_code="missing_token")

        try:
            header = jwt.get_unverified_header(token)
        except PyJWTError as exc:
            raise AuthenticationError(
                "Malformed JWT header.", error_code="malformed_token"
            ) from exc

        alg = header.get("alg")
        if (
            not isinstance(alg, str)
            or alg.lower() == "none"
            or alg not in self._settings.supabase_allowed_jwt_algorithms
        ):
            raise AuthenticationError(
                "Unsupported or disallowed JWT signing algorithm.",
                error_code="invalid_jwt_algorithm",
            )

        configured_audience = self._settings.supabase_jwt_audience
        if not configured_audience:
            raise AuthenticationError(
                "JWT audience is not configured.",
                error_code="auth_not_configured",
            )
        if any(
            char.isspace() or ord(char) < 0x21 or ord(char) == 0x7F
            for char in configured_audience
        ):
            raise AuthenticationError(
                "JWT audience configuration is invalid.",
                error_code="invalid_audience_config",
            )

        key: Any
        if alg.startswith("HS"):
            secret = self._settings.supabase_jwt_secret.get_secret_value()
            if not secret:
                raise AuthenticationError(
                    "Symmetric JWT verification key is not configured.",
                    error_code="auth_not_configured",
                )
            key = secret
        else:
            kid = header.get("kid")
            jwk_client: JWKProvider | None = None
            try:
                jwk_client = self._get_jwk_client()
                signing_key = jwk_client.get_signing_key_from_jwt(token)
                key = signing_key.key
                key_type, key_algorithm, compatible = _key_compatibility(signing_key, alg)
            except AuthenticationError:
                raise
            except Exception as exc:
                diagnostics = (
                    jwk_client.diagnostic_snapshot(kid)
                    if isinstance(jwk_client, _DiagnosticPyJWKClient)
                    else (None, None, None)
                )
                logger.warning(
                    "jwt_signing_key_resolution_failed",
                    algorithm=alg,
                    kid_present=isinstance(kid, str) and bool(kid),
                    kid_fingerprint=_kid_fingerprint_prefix(kid),
                    jwks_http_status=diagnostics[0],
                    jwks_key_count=diagnostics[1],
                    kid_matches_returned_key=diagnostics[2],
                    selected_key_type=None,
                    selected_key_algorithm=None,
                    key_compatible=None,
                    error_category=_jwks_error_category(
                        exc,
                        kid_matches=diagnostics[2],
                        key_count=diagnostics[1],
                    ),
                )
                raise AuthenticationError(
                    "Unable to resolve JWT signing key.",
                    error_code="invalid_jwt_signature",
                ) from exc
            diagnostics = (
                jwk_client.diagnostic_snapshot(kid)
                if isinstance(jwk_client, _DiagnosticPyJWKClient)
                else (None, None, None)
            )
            logger.info(
                "jwt_signing_key_resolved",
                algorithm=alg,
                kid_present=isinstance(kid, str) and bool(kid),
                kid_fingerprint=_kid_fingerprint_prefix(kid),
                jwks_http_status=diagnostics[0],
                jwks_key_count=diagnostics[1],
                kid_matches_returned_key=diagnostics[2],
                selected_key_type=key_type,
                selected_key_algorithm=key_algorithm,
                key_compatible=compatible,
            )

        expected_issuer = self._settings.resolved_jwt_issuer()
        if not expected_issuer:
            raise AuthenticationError(
                "JWT issuer is not configured.", error_code="auth_not_configured"
            )

        try:
            payload = jwt.decode(
                token,
                key=key,
                algorithms=[alg],
                issuer=expected_issuer,
                audience=configured_audience,
                options={
                    "require": ["sub", "exp", "iss"],
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_nbf": True,
                    "verify_iss": True,
                    "verify_aud": True,
                },
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("JWT has expired.", error_code="token_expired") from exc
        except jwt.ImmatureSignatureError as exc:
            raise AuthenticationError(
                "JWT is not yet valid.", error_code="token_not_yet_valid"
            ) from exc
        except jwt.InvalidIssuerError as exc:
            raise AuthenticationError("Invalid JWT issuer.", error_code="invalid_issuer") from exc
        except jwt.InvalidAudienceError as exc:
            raise AuthenticationError(
                "Invalid JWT audience.", error_code="invalid_audience"
            ) from exc
        except jwt.MissingRequiredClaimError as exc:
            if exc.claim == "aud":
                raise AuthenticationError(
                    "JWT is missing the required audience.", error_code="invalid_audience"
                ) from exc
            raise AuthenticationError("Invalid JWT token.", error_code="invalid_token") from exc
        except jwt.InvalidSignatureError as exc:
            raise AuthenticationError(
                "Invalid JWT signature.", error_code="invalid_signature"
            ) from exc
        except PyJWTError as exc:
            raise AuthenticationError("Invalid JWT token.", error_code="invalid_token") from exc

        raw_sub = payload.get("sub")
        try:
            user_id = UUID(str(raw_sub))
        except (ValueError, TypeError) as exc:
            raise AuthenticationError("Invalid JWT subject.", error_code="invalid_subject") from exc

        return VerifiedTokenClaims(
            user_id=user_id,
            issuer=str(payload["iss"]),
            audience=payload.get("aud"),
            expires_at=int(payload["exp"]),
            not_before=int(payload["nbf"]) if payload.get("nbf") is not None else None,
            algorithm=alg,
        )
