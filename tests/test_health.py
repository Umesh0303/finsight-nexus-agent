"""Tests for health and readiness endpoints."""

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.config.settings import Settings, get_settings
from src.main import create_app


async def test_health_endpoint_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == "0.1.0"
    assert body["environment"] == "development"
    assert "timestamp" in body


async def test_readiness_endpoint_returns_checks(client: AsyncClient) -> None:
    response = await client.get("/api/v1/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["configuration_valid"] is True
    assert body["checks"]["supabase_auth_configured"] is False
    assert body["checks"]["database_configured"] is False
    assert body["checks"]["gemini_configured"] is False


async def test_readiness_endpoint_isolated_from_external_env_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify test_settings isolation does not inherit an external .env DATABASE_URL."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        'DATABASE_URL="postgresql://user:pass@localhost:5432/db"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    isolated = Settings(_env_file=None)
    assert isolated.integration_readiness()["database_configured"] is False

    explicit = Settings(_env_file=None, database_url=SecretStr("postgresql://u:p@localhost:5432/d"))
    app = create_app(settings=explicit)
    app.dependency_overrides[get_settings] = lambda: explicit
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            response = await async_client.get("/api/v1/ready")
            assert response.status_code == 200
            assert response.json()["checks"]["database_configured"] is True
    finally:
        app.dependency_overrides.clear()
