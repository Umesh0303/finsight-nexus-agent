"""Unit tests for shared-database connection pool and timeout safeguards (Task 2)."""

import pytest
from pydantic import SecretStr, ValidationError
from src.config.settings import Settings, get_settings
from src.data_access.db import PostgresDatabase
from src.main import create_app


class _FailingPostgresDatabase:
    def __init__(self) -> None:
        self.closed = False

    async def open(self) -> None:
        raise RuntimeError("pool open failed")

    async def close(self) -> None:
        self.closed = True


def test_default_pool_and_timeout_bounds_are_conservative() -> None:
    settings = Settings(_env_file=None)
    assert settings.database_pool_min_size == 1
    assert settings.database_pool_max_size == 5
    assert settings.database_connect_timeout_seconds == 5.0
    assert settings.database_statement_timeout_ms == 8000
    assert settings.database_lock_timeout_ms == 5000
    assert settings.database_prepare_threshold is None


def test_rejects_excessive_pool_and_timeout_settings() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_pool_max_size=25)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_pool_min_size=6, database_pool_max_size=5)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_statement_timeout_ms=100)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_statement_timeout_ms=120000)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_lock_timeout_ms=100)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_connect_timeout_seconds=0.5)


def test_postgres_database_applies_timeouts_and_prepare_threshold_none() -> None:
    settings = Settings(
        _env_file=None,
        database_url=SecretStr("postgresql://u:p@localhost:5432/postgres"),
        database_pool_min_size=1,
        database_pool_max_size=4,
        database_connect_timeout_seconds=6.0,
        database_statement_timeout_ms=7000,
        database_lock_timeout_ms=3000,
        database_prepare_threshold=None,
    )
    db = PostgresDatabase(settings)
    assert db.prepare_threshold is None
    assert db._pool.min_size == 1
    assert db._pool.max_size == 4
    kwargs = db._pool.kwargs
    assert kwargs["prepare_threshold"] is None
    assert kwargs["connect_timeout"] == 6.0
    assert kwargs["options"] == "-c statement_timeout=7000 -c lock_timeout=3000"


def test_aggregate_connection_budget_defaults_and_limits() -> None:
    default_settings = Settings(_env_file=None)
    # 1*1*5 + 1*5 + 2 = 12 <= 15
    assert default_settings.total_nexus_db_connections() == 12
    assert default_settings.nexus_max_total_db_connections == 15

    # Valid scaled deployment within explicit budget
    scaled = Settings(
        _env_file=None,
        api_instances=2,
        api_workers=1,
        database_pool_max_size=3,
        worker_instances=2,
        worker_database_pool_max_size=3,
        aux_database_pool_connections=2,
        nexus_max_total_db_connections=15,
    )
    assert scaled.total_nexus_db_connections() == 14

    # Fails closed when Render scaling / Uvicorn workers exceed global budget
    with pytest.raises(ValidationError, match="Aggregate NEXUS DB connection budget exceeded"):
        Settings(
            _env_file=None,
            api_instances=2,
            api_workers=2,
            database_pool_max_size=4,
            worker_instances=1,
            worker_database_pool_max_size=4,
            aux_database_pool_connections=2,
            nexus_max_total_db_connections=15,
        )


def test_worker_pool_role_uses_worker_database_pool_max_size() -> None:
    settings = Settings(
        _env_file=None,
        database_url=SecretStr("postgresql://u:p@localhost:5432/postgres"),
        database_pool_max_size=5,
        worker_database_pool_max_size=3,
        nexus_max_total_db_connections=15,
    )
    api_db = PostgresDatabase(settings, role="api")
    worker_db = PostgresDatabase(settings, role="worker")
    assert api_db._pool.max_size == 5
    assert worker_db._pool.max_size == 3
    with pytest.raises(ValueError, match="role must be either"):
        PostgresDatabase(settings, role="scheduler")  # type: ignore[arg-type]


def test_app_dependencies_use_explicit_dotenv_free_settings() -> None:
    settings = Settings(_env_file=None, environment="staging")
    app = create_app(settings=settings)

    assert app.dependency_overrides[get_settings]() is settings


async def test_app_lifespan_closes_pool_when_startup_open_fails() -> None:
    app = create_app(settings=Settings(_env_file=None))
    db = _FailingPostgresDatabase()
    app.state.postgres_db = db

    with pytest.raises(RuntimeError, match="pool open failed"):
        async with app.router.lifespan_context(app):
            pytest.fail("Lifespan should not start when the database pool fails to open.")

    assert db.closed
