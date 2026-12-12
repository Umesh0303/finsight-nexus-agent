"""Tests for Pydantic settings validation and security invariants."""

import pytest
from pydantic import SecretStr, ValidationError
from src.config.settings import Settings


def test_settings_rejects_wildcard_cors_in_production() -> None:
    with pytest.raises(ValidationError, match="Wildcard '\\*' CORS origin"):
        Settings(
            environment="production",
            debug=False,
            cors_allowed_origins=["*"],
            cors_allow_credentials=True,
        )


def test_settings_rejects_debug_in_production() -> None:
    with pytest.raises(ValidationError, match="debug=True is not permitted"):
        Settings(
            environment="production",
            debug=True,
            cors_allowed_origins=["https://app.finsight.example"],
        )


def test_settings_rejects_unsafe_schema_name() -> None:
    with pytest.raises(ValidationError, match="agent_db_schema"):
        Settings(agent_db_schema="agent_system; DROP TABLE profiles;--")


def test_secrets_are_masked_in_repr() -> None:
    settings = Settings(
        gemini_api_key=SecretStr("super-secret-gemini-key"),
        supabase_jwt_secret=SecretStr("super-secret-jwt"),
    )
    rendered = repr(settings)
    assert "super-secret-gemini-key" not in rendered
    assert "super-secret-jwt" not in rendered
