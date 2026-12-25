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
    supabase_jwt_audience: str = ""
    supabase_jwt_issuer: str = ""
    supabase_jwks_url: str = ""
    supabase_allowed_jwt_algorithms: list[str] = Field(
        default_factory=lambda: ["ES256", "RS256", "HS256"]
    )
    supabase_jwks_cache_ttl_seconds: int = Field(default=300, ge=30, le=86400)
    supabase_active_account_statuses: list[str] = Field(default_factory=lambda: ["active"])
    database_url: SecretStr = SecretStr("")
    worker_database_url: SecretStr = SecretStr("")
    staging_database_url: SecretStr = SecretStr("")
    staging_worker_database_url: SecretStr = SecretStr("")
    staging_project_ref: str = ""
    staging_allowed_db_name: str = ""
    staging_environment: str = ""
    agent_db_schema: str = "agent_system"
    persistence_backend: Literal["memory", "postgres"] = "memory"
    task_execution_mode: Literal["inline", "worker"] = "inline"
    enable_live_agent_data: bool = False
    database_pool_min_size: int = Field(default=1, ge=1, le=10)
    database_pool_max_size: int = Field(default=5, ge=1, le=20)
    worker_database_pool_max_size: int = Field(default=5, ge=1, le=20)
    api_instances: int = Field(default=1, ge=1, le=10)
    api_workers: int = Field(default=1, ge=1, le=4)
    worker_instances: int = Field(default=1, ge=0, le=10)
    aux_database_pool_connections: int = Field(default=2, ge=0, le=10)
    nexus_max_total_db_connections: int = Field(default=15, ge=2, le=50)
    database_connect_timeout_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    database_statement_timeout_ms: int = Field(default=8000, ge=500, le=60000)
    database_lock_timeout_ms: int = Field(default=5000, ge=250, le=30000)
    database_prepare_threshold: int | None = None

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

    @field_validator("supabase_jwt_audience", mode="before")
    @classmethod
    def validate_jwt_audience(cls, value: object) -> str:
        """Normalize an optional audience and reject malformed configured values."""
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("supabase_jwt_audience must be a string.")
        normalized = value.strip()
        if any(char.isspace() or ord(char) < 0x21 or ord(char) == 0x7F for char in normalized):
            raise ValueError(
                "supabase_jwt_audience must not contain whitespace or control characters."
            )
        return normalized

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
        if self.staging_environment:
            staging_env = self.staging_environment.strip().lower()
            if staging_env != "staging":
                raise ValueError("staging_environment must be 'staging' when configured.")
            if self.environment == "production":
                raise ValueError(
                    "Conflicting environment settings: STAGING_ENVIRONMENT='staging' "
                    "cannot be combined with ENVIRONMENT='production'."
                )
            if self.persistence_backend == "postgres":
                from src.data_access.test_safety import validate_staging_target

                other_dsns = (
                    self.database_url.get_secret_value(),
                    self.worker_database_url.get_secret_value(),
                )
                api_staging = self.staging_database_url.get_secret_value().strip()
                validate_staging_target(
                    staging_dsn=api_staging,
                    staging_project_ref=self.staging_project_ref,
                    staging_allowed_db_name=self.staging_allowed_db_name,
                    staging_environment=self.staging_environment,
                    environment=self.environment,
                    role="api",
                    other_non_staging_dsns=other_dsns,
                )
                if self.task_execution_mode == "worker":
                    worker_staging = self.staging_worker_database_url.get_secret_value().strip()
                    validate_staging_target(
                        staging_dsn=worker_staging,
                        staging_project_ref=self.staging_project_ref,
                        staging_allowed_db_name=self.staging_allowed_db_name,
                        staging_environment=self.staging_environment,
                        environment=self.environment,
                        role="worker",
                        other_non_staging_dsns=other_dsns,
                    )
                    if worker_staging == api_staging:
                        raise ValueError(
                            "STAGING_WORKER_DATABASE_URL must use a separate login identity "
                            "from STAGING_DATABASE_URL."
                        )
        if self.environment == "production" and self.debug:
            raise ValueError("debug=True is not permitted when environment='production'.")
        if self.task_execution_mode == "worker" and self.persistence_backend != "postgres":
            raise ValueError(
                "task_execution_mode='worker' requires persistence_backend='postgres'."
            )
        if (
            self.environment in {"staging", "production"}
            and self.persistence_backend == "postgres"
            and self.task_execution_mode == "worker"
            and self.staging_environment.strip().lower() != "staging"
        ):
            api_dsn = self.database_url.get_secret_value().strip()
            worker_dsn = self.worker_database_url.get_secret_value().strip()
            if not worker_dsn:
                raise ValueError(
                    "worker_database_url must be configured separately in staging/production "
                    "worker mode."
                )
            if api_dsn and worker_dsn == api_dsn:
                raise ValueError(
                    "worker_database_url must use a separate login identity from database_url."
                )
        if self.database_pool_min_size > self.database_pool_max_size:
            raise ValueError(
                "database_pool_min_size cannot exceed database_pool_max_size."
            )
        if self.database_pool_min_size > self.worker_database_pool_max_size:
            raise ValueError(
                "database_pool_min_size cannot exceed worker_database_pool_max_size."
            )
        total_connections = self.total_nexus_db_connections()
        if total_connections > self.nexus_max_total_db_connections:
            raise ValueError(
                f"Aggregate NEXUS DB connection budget exceeded: "
                f"{total_connections} > {self.nexus_max_total_db_connections} "
                f"(api={self.api_instances}x{self.api_workers}x{self.database_pool_max_size}, "
                f"worker={self.worker_instances}x{self.worker_database_pool_max_size}, "
                f"aux={self.aux_database_pool_connections})."
            )
        return self

    def total_nexus_db_connections(self) -> int:
        """Compute worst-case aggregate NEXUS PostgreSQL connections across all processes."""
        return (
            (self.api_instances * self.api_workers * self.database_pool_max_size)
            + (self.worker_instances * self.worker_database_pool_max_size)
            + self.aux_database_pool_connections
        )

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
                self.supabase_jwt_audience
                and (
                    self.resolved_jwks_url()
                    or self.supabase_jwt_secret.get_secret_value()
                )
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
