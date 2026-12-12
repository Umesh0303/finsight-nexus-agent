"""Pytest fixtures for Phase 1 FastAPI tests."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from src.config.settings import Settings
from src.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    """Return isolated test settings without reading external .env files."""
    return Settings(
        environment="development",
        debug=True,
        log_level="DEBUG",
        log_json=False,
        cors_allowed_origins=["http://localhost:3000"],
    )


@pytest.fixture
async def client(test_settings: Settings) -> AsyncIterator[AsyncClient]:
    """Async HTTPX client bound to the FastAPI ASGI app."""
    app = create_app(settings=test_settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client
