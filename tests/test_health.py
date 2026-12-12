"""Tests for health and readiness endpoints."""

from httpx import AsyncClient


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
