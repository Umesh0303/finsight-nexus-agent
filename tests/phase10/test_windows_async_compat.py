"""Tests for Windows psycopg async event-loop compatibility guard."""

import asyncio
import sys

import pytest
from pydantic import SecretStr
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only ProactorEventLoop check")
def test_postgres_database_open_fails_fast_on_proactor_loop() -> None:
    """Opening PostgresDatabase inside Windows ProactorEventLoop must fail fast."""
    settings = Settings(
        _env_file=None,
        database_url=SecretStr("postgresql://user:pass@localhost:5432/postgres"),
    )
    db = PostgresDatabase(settings)

    async def _attempt_open() -> None:
        await db.open()

    loop = asyncio.ProactorEventLoop()
    try:
        with pytest.raises(RuntimeError, match="SelectorEventLoop"):
            loop.run_until_complete(_attempt_open())
    finally:
        loop.close()


async def test_phase10_runs_on_selector_event_loop_on_windows() -> None:
    """Phase 10 async tests run under SelectorEventLoop on Windows without global side effects."""
    if sys.platform == "win32":
        assert isinstance(asyncio.get_running_loop(), asyncio.SelectorEventLoop)
