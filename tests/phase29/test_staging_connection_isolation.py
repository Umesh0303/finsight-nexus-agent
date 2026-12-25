"""Phase 29.3 tests for dedicated Supabase staging configuration and connection isolation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr
from scripts.phase29_3_verify_staging_connection import verify_staging_connection
from src.config.logging import _scrub_sensitive_fields
from src.config.settings import Settings
from src.data_access.db import resolve_database_dsn
from src.data_access.test_safety import (
    PRODUCTION_SUPABASE_PROJECT_REF,
    TestEnvironmentSafetyError,
    validate_isolated_test_target,
    validate_staging_target,
)

_STAGING_REF = "stgtestref1234"
_STAGING_API_DSN = (
    f"postgresql://nexus_api_login:stg_api_secret_pw@db.{_STAGING_REF}.supabase.co:5432/postgres"
)
_STAGING_WORKER_DSN = (
    f"postgresql://nexus_worker_login:stg_wrk_secret_pw@db.{_STAGING_REF}.supabase.co:5432/postgres"
)
_PROD_API_DSN = (
    f"postgresql://nexus_api_login:prod_api_secret_pw@"
    f"db.{PRODUCTION_SUPABASE_PROJECT_REF}.supabase.co:5432/postgres"
)
_PROD_WORKER_DSN = (
    f"postgresql://nexus_worker_login:prod_wrk_secret_pw@"
    f"db.{PRODUCTION_SUPABASE_PROJECT_REF}.supabase.co:5432/postgres"
)


# ---------------------------------------------------------------------------
# Configuration tests
# ---------------------------------------------------------------------------


def test_missing_staging_url_is_rejected() -> None:
    with pytest.raises(ValueError, match="STAGING_DATABASE_URL"):
        validate_staging_target(
            staging_dsn="",
            staging_project_ref=_STAGING_REF,
            staging_allowed_db_name="postgres",
            staging_environment="staging",
            environment="staging",
        )


def test_missing_or_empty_staging_project_ref_is_rejected() -> None:
    with pytest.raises(ValueError, match="STAGING_PROJECT_REF"):
        validate_staging_target(
            staging_dsn=_STAGING_API_DSN,
            staging_project_ref="",
            staging_allowed_db_name="postgres",
            staging_environment="staging",
            environment="staging",
        )


def test_production_project_ref_is_rejected() -> None:
    with pytest.raises(ValueError, match="production Supabase project reference"):
        validate_staging_target(
            staging_dsn=_PROD_API_DSN,
            staging_project_ref=PRODUCTION_SUPABASE_PROJECT_REF,
            staging_allowed_db_name="postgres",
            staging_environment="staging",
            environment="staging",
        )


def test_invalid_database_name_is_rejected() -> None:
    with pytest.raises(ValueError, match="STAGING_ALLOWED_DB_NAME"):
        validate_staging_target(
            staging_dsn=_STAGING_API_DSN,
            staging_project_ref=_STAGING_REF,
            staging_allowed_db_name="other_db",
            staging_environment="staging",
            environment="staging",
        )


def test_explicit_staging_configuration_accepted_when_valid() -> None:
    settings = Settings(
        _env_file=None,
        environment="staging",
        persistence_backend="postgres",
        task_execution_mode="worker",
        staging_environment="staging",
        staging_project_ref=_STAGING_REF,
        staging_allowed_db_name="postgres",
        staging_database_url=SecretStr(_STAGING_API_DSN),
        staging_worker_database_url=SecretStr(_STAGING_WORKER_DSN),
    )
    assert resolve_database_dsn(settings, role="api") == _STAGING_API_DSN
    assert resolve_database_dsn(settings, role="worker") == _STAGING_WORKER_DSN


# ---------------------------------------------------------------------------
# Isolation tests
# ---------------------------------------------------------------------------


def test_production_dsn_cannot_be_used_as_staging_dsn() -> None:
    with pytest.raises(ValueError, match="production Supabase project"):
        validate_staging_target(
            staging_dsn=_PROD_API_DSN,
            staging_project_ref=_STAGING_REF,
            staging_allowed_db_name="postgres",
            staging_environment="staging",
            environment="staging",
        )


def test_staging_cannot_fall_back_to_production_url() -> None:
    with pytest.raises(ValueError, match="fallback to production DATABASE_URL is forbidden"):
        Settings(
            _env_file=None,
            environment="staging",
            persistence_backend="postgres",
            staging_environment="staging",
            staging_project_ref=_STAGING_REF,
            staging_allowed_db_name="postgres",
            database_url=SecretStr(_PROD_API_DSN),
            staging_database_url=SecretStr(""),
        )


def test_api_and_worker_staging_connections_use_only_staging_config() -> None:
    settings = Settings(
        _env_file=None,
        environment="staging",
        persistence_backend="postgres",
        task_execution_mode="worker",
        staging_environment="staging",
        staging_project_ref=_STAGING_REF,
        staging_allowed_db_name="postgres",
        staging_database_url=SecretStr(_STAGING_API_DSN),
        staging_worker_database_url=SecretStr(_STAGING_WORKER_DSN),
        database_url=SecretStr(_PROD_API_DSN),
        worker_database_url=SecretStr(_PROD_WORKER_DSN),
    )
    assert resolve_database_dsn(settings, role="api") == _STAGING_API_DSN
    assert resolve_database_dsn(settings, role="worker") == _STAGING_WORKER_DSN


def test_test_connection_cannot_silently_use_production_configuration() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="DATABASE_URL must be present"):
        validate_isolated_test_target(
            dsn=_STAGING_API_DSN,
            schema="agent_system_test",
            environment="staging",
            allow_destructive_cleanup=True,
            app_dsn=None,
            require_app_dsn=True,
        )

    with pytest.raises(TestEnvironmentSafetyError, match="same Supabase project"):
        validate_isolated_test_target(
            dsn=_PROD_API_DSN,
            schema="agent_system_test",
            environment="staging",
            allow_destructive_cleanup=True,
            app_dsn=_PROD_API_DSN,
            require_app_dsn=True,
        )


def test_conflicting_environment_settings_fail_closed() -> None:
    with pytest.raises(ValueError, match="Conflicting environment settings"):
        Settings(
            _env_file=None,
            environment="production",
            staging_environment="staging",
        )


def test_verify_script_exits_safely_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key in (
        "STAGING_DATABASE_URL",
        "STAGING_ENVIRONMENT",
        "STAGING_PROJECT_REF",
        "STAGING_ALLOWED_DB_NAME",
    ):
        monkeypatch.delenv(key, raising=False)
    exit_code = verify_staging_connection()
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["status"] == "NOT_CONFIGURED"


# ---------------------------------------------------------------------------
# Secret safety tests
# ---------------------------------------------------------------------------


def test_exceptions_do_not_reveal_dsns_or_passwords() -> None:
    with pytest.raises(ValueError) as exc_info:
        validate_staging_target(
            staging_dsn=_PROD_API_DSN,
            staging_project_ref=_STAGING_REF,
            staging_allowed_db_name="postgres",
            staging_environment="staging",
            environment="staging",
        )
    msg = str(exc_info.value)
    assert "prod_api_secret_pw" not in msg
    assert "postgresql://" not in msg


def test_logs_redact_staging_database_urls() -> None:
    event = _scrub_sensitive_fields(
        None,
        "info",
        {
            "staging_database_url": _STAGING_API_DSN,
            "staging_worker_database_url": _STAGING_WORKER_DSN,
            "database_url": _PROD_API_DSN,
            "worker_database_url": _PROD_WORKER_DSN,
            "safe_field": "ok",
        },
    )
    assert event["staging_database_url"] == "[REDACTED]"
    assert event["staging_worker_database_url"] == "[REDACTED]"
    assert event["database_url"] == "[REDACTED]"
    assert event["worker_database_url"] == "[REDACTED]"
    assert event["safe_field"] == "ok"


def test_reports_contain_no_credentials_and_gitignore_protects_dotenv() -> None:
    gitignore = Path(".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in gitignore
    assert ".env.*" in gitignore
    assert "!.env.example" in gitignore

    for doc_name in (
        "PHASE29_3_SUPABASE_STAGING_SETUP.md",
        "PHASE29_3_CONNECTION_ISOLATION_REVIEW.md",
        "PHASE29_3_STAGING_CONFIGURATION_REFERENCE.md",
    ):
        text = Path(doc_name).read_text(encoding="utf-8")
        assert "stg_api_secret_pw" not in text
        assert "prod_api_secret_pw" not in text
