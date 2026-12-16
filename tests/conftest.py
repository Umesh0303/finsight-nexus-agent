"""Pytest fixtures for Phase 1 FastAPI tests."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from src.config.settings import Settings, get_settings
from src.main import create_app


@pytest.fixture
def test_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Return isolated test settings without reading external .env files."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return Settings(
        _env_file=None,
        environment="development",
        debug=True,
        log_level="DEBUG",
        log_json=False,
        cors_allowed_origins=["http://localhost:3000"],
    )


@pytest.fixture
async def client(test_settings: Settings) -> AsyncIterator[AsyncClient]:
    """Async HTTPX client bound to the FastAPI ASGI app."""
    get_settings.cache_clear()
    app = create_app(settings=test_settings)
    app.dependency_overrides[get_settings] = lambda: test_settings
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            yield async_client
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
