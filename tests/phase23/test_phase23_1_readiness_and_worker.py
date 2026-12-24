"""Phase 23.1 tests for PostgreSQL readiness probe and worker settings injection."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src import worker as worker_mod
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase
from src.main import create_app


@pytest.mark.asyncio
async def test_readiness_postgres_success() -> None:
    settings = Settings(
        _env_file=None,
        persistence_backend="postgres",
        database_url=SecretStr("postgresql://nexus_api_login:pw@h:6543/postgres"),
    )
    app = create_app(settings=settings)
    mock_db = MagicMock()
    mock_db.health_check = AsyncMock(return_value=True)
    app.state.postgres_db = mock_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"]["database_configured"] is True
    assert body["checks"]["database_reachable"] is True
    mock_db.health_check.assert_awaited_once()


@pytest.mark.asyncio
async def test_readiness_postgres_failure_returns_503_without_leaking_secrets() -> None:
    settings = Settings(
        _env_file=None,
        persistence_backend="postgres",
        database_url=SecretStr("postgresql://nexus_api_login:SuperSecret99@h:6543/postgres"),
    )
    app = create_app(settings=settings)
    mock_db = MagicMock()
    mock_db.health_check = AsyncMock(
        side_effect=RuntimeError("connection failed for postgresql://nexus_api_login:SuperSecret99@h")
    )
    app.state.postgres_db = mock_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/ready")
    assert resp.status_code == 503
    assert "SuperSecret99" not in resp.text
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database_reachable"] is False


@pytest.mark.asyncio
async def test_readiness_postgres_missing_db_instance_returns_503() -> None:
    settings = Settings(
        _env_file=None,
        persistence_backend="postgres",
        database_url=SecretStr("postgresql://nexus_api_login:pw@h:6543/postgres"),
    )
    app = create_app(settings=settings)
    app.state.postgres_db = None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database_reachable"] is False


@pytest.mark.asyncio
async def test_readiness_memory_mode_remains_200() -> None:
    settings = Settings(_env_file=None, persistence_backend="memory")
    app = create_app(settings=settings)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"]["database_configured"] is False
    assert "database_reachable" not in body["checks"]


@pytest.mark.asyncio
async def test_worker_main_injects_settings_and_uses_worker_db_role() -> None:
    fake_settings = Settings(
        _env_file=None,
        environment="staging",
        persistence_backend="postgres",
        task_execution_mode="worker",
        database_url=SecretStr("postgresql://nexus_api_login:api_pw@h:6543/postgres"),
        worker_database_url=SecretStr("postgresql://nexus_worker_login:wrk_pw@h:6543/postgres"),
    )
    captured: dict[str, Any] = {}

    class _FakeDB:
        def __init__(self, settings: Settings, *, role: str = "api") -> None:
            captured["db_role"] = role
            captured["db_settings"] = settings

        async def open(self) -> None:
            return None

        async def close(self) -> None:
            return None

        async def verify_non_privileged_runtime_role(self) -> str:
            return "nexus_worker_login"

    class _FakeOrch:
        def __init__(self, *, permission_engine: Any, settings: Settings | None = None) -> None:
            _ = permission_engine
            captured["orch_settings"] = settings

    class _FakeWorker:
        def __init__(self, **kwargs: Any) -> None:
            _ = kwargs

        def request_stop(self) -> None:
            return None

        async def run_forever(self) -> None:
            return None

    with (
        patch.object(worker_mod, "Settings", return_value=fake_settings),
        patch.object(worker_mod, "PostgresDatabase", _FakeDB),
        patch.object(worker_mod, "NexusOrchestrator", _FakeOrch),
        patch.object(worker_mod, "NexusBackgroundWorker", _FakeWorker),
    ):
        await worker_mod._run_worker_main()

    assert captured["db_role"] == "worker"
    assert captured["orch_settings"] is fake_settings

    # Verify PostgresDatabase(role="worker") uses worker_database_url, not database_url
    real_worker_db = PostgresDatabase(fake_settings, role="worker")
    assert "nexus_worker_login" in real_worker_db._pool.conninfo
    assert "nexus_api_login" not in real_worker_db._pool.conninfo
