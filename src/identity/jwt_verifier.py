"""Cryptographic Supabase JWT verification (JWKS RS256/ES256 and HS256)."""

from typing import Any, Protocol
from uuid import UUID

import jwt
from jwt import PyJWKClient, PyJWTError

from src.api.exceptions import AuthenticationError
from src.config.settings import Settings
from src.identity.models import VerifiedTokenClaims


class JWKProvider(Protocol):
    """Protocol for retrieving signing keys from a JWKS endpoint."""

    def get_signing_key_from_jwt(self, token: str) -> Any: ...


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
        self._jwk_client = PyJWKClient(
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
            try:
                signing_key = self._get_jwk_client().get_signing_key_from_jwt(token)
                key = signing_key.key
            except AuthenticationError:
                raise
            except Exception as exc:
                raise AuthenticationError(
                    "Unable to resolve JWT signing key.",
                    error_code="invalid_jwt_signature",
                ) from exc

        expected_issuer = self._settings.resolved_jwt_issuer()
        if not expected_issuer:
            raise AuthenticationError(
                "JWT issuer is not configured.", error_code="auth_not_configured"
            )

        expected_audience = self._settings.supabase_jwt_audience or None

        try:
            payload = jwt.decode(
                token,
                key=key,
                algorithms=[alg],
                issuer=expected_issuer,
                audience=expected_audience,
                options={
                    "require": ["sub", "exp", "iss"],
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_nbf": True,
                    "verify_iss": True,
                    "verify_aud": expected_audience is not None,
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
