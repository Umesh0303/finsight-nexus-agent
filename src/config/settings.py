"""Application configuration using Pydantic Settings.

All configuration is loaded from environment variables (or a local .env file).
Secrets use Pydantic SecretStr so they are masked in logs and reprs.
"""

import re
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated runtime settings for the FinSight AI Multi-Agent Service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Application ---
    app_name: str = Field(default="FinSight AI Multi-Agent Service", min_length=1)
    app_version: str = Field(default="0.1.0", min_length=1)
    environment: Literal["development", "staging", "production"] = "development"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_json: bool = True

    # --- Server ---
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)

    # --- CORS ---
    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://localhost:5173"]
    )
    cors_allow_credentials: bool = True

    # --- Rate Limiting (In-Memory Single-Worker) ---
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_auth_requests: int = Field(default=60, ge=1, le=10000)
    rate_limit_expensive_requests: int = Field(default=20, ge=1, le=10000)
    rate_limit_unauthenticated_requests: int = Field(default=30, ge=1, le=10000)
    rate_limit_trusted_proxies: list[str] = Field(default_factory=list)

    # --- Future Phase Integration Placeholders (Phases 2-11) ---
    supabase_url: str = ""
    supabase_anon_key: SecretStr = SecretStr("")
    supabase_jwt_secret: SecretStr = SecretStr("")
    supabase_jwt_audience: str = "authenticated"
    supabase_jwt_issuer: str = ""
    supabase_jwks_url: str = ""
    supabase_allowed_jwt_algorithms: list[str] = Field(
        default_factory=lambda: ["ES256", "RS256", "HS256"]
    )
    supabase_jwks_cache_ttl_seconds: int = Field(default=300, ge=30, le=86400)
    supabase_active_account_statuses: list[str] = Field(default_factory=lambda: ["active"])
    database_url: SecretStr = SecretStr("")
    agent_db_schema: str = "agent_system"

    gemini_api_key: SecretStr = SecretStr("")
    gemini_flash_model: str = "gemini-2.5-flash"
    gemini_pro_model: str = "gemini-2.5-pro"

    finsight_rag_api_url: str = ""
    finsight_rag_api_key: SecretStr = SecretStr("")
    finsight_core_api_url: str = ""
    finsight_core_api_key: SecretStr = SecretStr("")

    @field_validator("agent_db_schema")
    @classmethod
    def validate_schema_name(cls, value: str) -> str:
        """Ensure DB schema name is a safe PostgreSQL identifier."""
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", value):
            raise ValueError(
                "agent_db_schema must be a lowercase PostgreSQL identifier (a-z, 0-9, _)."
            )
        return value

    @model_validator(mode="after")
    def validate_security_invariants(self) -> "Settings":
        """Enforce safe CORS and debug settings in non-development environments."""
        if (
            self.environment in {"staging", "production"}
            and self.cors_allow_credentials
            and "*" in self.cors_allowed_origins
        ):
            raise ValueError(
                "Wildcard '*' CORS origin cannot be combined with allow_credentials=True "
                "in staging or production."
            )
        if self.environment == "production" and self.debug:
            raise ValueError("debug=True is not permitted when environment='production'.")
        return self

    def resolved_jwt_issuer(self) -> str:
        """Return configured JWT issuer or derive default Supabase auth issuer."""
        if self.supabase_jwt_issuer:
            return self.supabase_jwt_issuer.rstrip("/")
        if self.supabase_url:
            return f"{self.supabase_url.rstrip('/')}/auth/v1"
        return ""

    def resolved_jwks_url(self) -> str:
        """Return configured JWKS URL or derive default Supabase JWKS endpoint."""
        if self.supabase_jwks_url:
            return self.supabase_jwks_url
        if self.supabase_url:
            return f"{self.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
        return ""

    def integration_readiness(self) -> dict[str, bool]:
        """Report whether optional downstream integration configs are populated."""
        return {
            "supabase_auth_configured": bool(
                self.resolved_jwks_url() or self.supabase_jwt_secret.get_secret_value()
            ),
            "database_configured": bool(self.database_url.get_secret_value()),
            "gemini_configured": bool(self.gemini_api_key.get_secret_value()),
            "finsight_rag_configured": bool(
                self.finsight_rag_api_url and self.finsight_rag_api_key.get_secret_value()
            ),
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
