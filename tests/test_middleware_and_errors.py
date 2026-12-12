"""Tests for correlation IDs, CORS, and centralized exception handlers."""

from httpx import AsyncClient


async def test_correlation_id_is_generated_and_returned(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert "X-Correlation-ID" in response.headers
    assert len(response.headers["X-Correlation-ID"]) > 0


async def test_correlation_id_propagates_incoming_header(client: AsyncClient) -> None:
    response = await client.get(
        "/api/v1/health",
        headers={"X-Correlation-ID": "req-trace-123"},
    )
    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"] == "req-trace-123"


async def test_cors_allows_configured_origin(client: AsyncClient) -> None:
    response = await client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


async def test_unknown_route_returns_standardized_error_envelope(client: AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["error_code"] == "http_404"
    assert "correlation_id" in body
    assert "timestamp" in body
