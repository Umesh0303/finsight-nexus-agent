"""Async PostgreSQL connection pool, Unit of Work, and durable fencing tokens."""

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal
from uuid import UUID

from psycopg import AsyncConnection, sql
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from src.config.settings import Settings
from src.data_access.test_safety import validate_safe_schema_name, validate_staging_target


class StaleFencingTokenError(RuntimeError):
    """Raised when a worker attempts an authoritative write with a stale fencing token."""


class InvalidStateTransitionError(ValueError):
    """Raised when a state transition violates lifecycle invariants."""


def _ensure_compatible_event_loop() -> None:
    """Fail fast on Windows if psycopg async pool is opened on ProactorEventLoop."""
    if sys.platform != "win32":
        return
    proactor_cls = getattr(asyncio, "ProactorEventLoop", None)
    if proactor_cls is None:
        return
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if isinstance(running_loop, proactor_cls):
        raise RuntimeError(
            "psycopg async pool requires SelectorEventLoop on Windows; "
            "configure WindowsSelectorEventLoopPolicy() before starting the event loop."
        )


def resolve_database_dsn(settings: Settings, *, role: Literal["api", "worker"]) -> str:
    """Resolve and validate the PostgreSQL DSN for the requested runtime role."""
    if role not in {"api", "worker"}:
        raise ValueError("role must be either 'api' or 'worker'.")

    if settings.staging_environment.strip().lower() == "staging":
        other_dsns = (
            settings.database_url.get_secret_value(),
            settings.worker_database_url.get_secret_value(),
        )
        api_staging_dsn = settings.staging_database_url.get_secret_value().strip()
        if role == "worker":
            worker_staging_dsn = settings.staging_worker_database_url.get_secret_value().strip()
            validate_staging_target(
                staging_dsn=worker_staging_dsn,
                staging_project_ref=settings.staging_project_ref,
                staging_allowed_db_name=settings.staging_allowed_db_name,
                staging_environment=settings.staging_environment,
                environment=settings.environment,
                role="worker",
                other_non_staging_dsns=other_dsns,
            )
            if api_staging_dsn and worker_staging_dsn == api_staging_dsn:
                raise ValueError(
                    "STAGING_WORKER_DATABASE_URL must use a separate login identity "
                    "from STAGING_DATABASE_URL."
                )
            return worker_staging_dsn

        validate_staging_target(
            staging_dsn=api_staging_dsn,
            staging_project_ref=settings.staging_project_ref,
            staging_allowed_db_name=settings.staging_allowed_db_name,
            staging_environment=settings.staging_environment,
            environment=settings.environment,
            role="api",
            other_non_staging_dsns=other_dsns,
        )
        return api_staging_dsn

    if role == "worker":
        dsn = (
            settings.worker_database_url.get_secret_value()
            or settings.database_url.get_secret_value()
        )
    else:
        dsn = settings.database_url.get_secret_value()
    if not dsn:
        raise ValueError("database_url must be configured when persistence_backend='postgres'.")
    return dsn


class PostgresDatabase:
    """Managed async PostgreSQL pool compatible with Supabase transaction poolers."""

    def __init__(self, settings: Settings, *, role: Literal["api", "worker"] = "api") -> None:
        dsn = resolve_database_dsn(settings, role=role)
        self._role: Literal["api", "worker"] = role
        self._schema = validate_safe_schema_name(settings.agent_db_schema)
        self._prepare_threshold = settings.database_prepare_threshold
        self._connect_timeout_seconds = settings.database_connect_timeout_seconds
        self._statement_timeout_ms = settings.database_statement_timeout_ms
        self._lock_timeout_ms = settings.database_lock_timeout_ms
        max_size = (
            settings.worker_database_pool_max_size
            if role == "worker"
            else settings.database_pool_max_size
        )
        pg_options = (
            f"-c statement_timeout={settings.database_statement_timeout_ms} "
            f"-c lock_timeout={settings.database_lock_timeout_ms}"
        )
        self._pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
            conninfo=dsn,
            min_size=settings.database_pool_min_size,
            max_size=max_size,
            open=False,
            kwargs={
                "autocommit": False,
                "prepare_threshold": settings.database_prepare_threshold,
                "connect_timeout": settings.database_connect_timeout_seconds,
                "options": pg_options,
                "row_factory": dict_row,
            },
        )

    @property
    def schema(self) -> str:
        """Return validated target PostgreSQL schema name."""
        return self._schema

    @property
    def role(self) -> Literal["api", "worker"]:
        """Return configured runtime role ('api' or 'worker')."""
        return self._role

    @property
    def prepare_threshold(self) -> int | None:
        """Return configured psycopg prepared-statement threshold."""
        return self._prepare_threshold

    async def open(self) -> None:
        """Open the async connection pool."""
        _ensure_compatible_event_loop()
        await self._pool.open(wait=True)

    async def close(self) -> None:
        """Close the async connection pool cleanly."""
        await self._pool.close()

    async def health_check(self) -> bool:
        """Execute a lightweight liveness query against PostgreSQL."""
        async with self._pool.connection() as conn:
            cur = await conn.execute("SELECT 1 AS ok")
            row = await cur.fetchone()
            await conn.commit()
            return bool(row and row.get("ok") == 1)

    async def verify_non_privileged_runtime_role(self) -> str:
        """Verify non-privileged, NOBYPASSRLS, and API/worker role-separated DB identity."""
        async with self._pool.connection() as conn:
            cur = await conn.execute("SELECT current_user AS role_name")
            basic_row = await cur.fetchone()
            role_name = (
                str(basic_row["role_name"]) if basic_row and "role_name" in basic_row else ""
            )
            if role_name in {"postgres", "supabase_admin"}:
                await conn.commit()
                raise RuntimeError(
                    f"Privileged database role '{role_name}' is prohibited for runtime access."
                )

            cur2 = await conn.execute(
                """
                SELECT
                    COALESCE(r.rolsuper, false) AS is_super,
                    COALESCE(r.rolbypassrls, false) AS bypass_rls,
                    CASE
                        WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_api_role')
                        THEN pg_has_role(current_user, 'nexus_api_role', 'member')
                        ELSE false
                    END AS has_api_role,
                    CASE
                        WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_worker_role')
                        THEN pg_has_role(current_user, 'nexus_worker_role', 'member')
                        ELSE false
                    END AS has_worker_role
                FROM pg_roles r
                WHERE r.rolname = current_user
                """
            )
            row = await cur2.fetchone()
            await conn.commit()
            if row and bool(row.get("is_super")):
                raise RuntimeError(
                    f"Superuser database role '{role_name}' is prohibited for runtime access."
                )
            if row and bool(row.get("bypass_rls")):
                raise RuntimeError(
                    f"BYPASSRLS database role '{role_name}' is prohibited for runtime access."
                )
            has_api_role = bool(row.get("has_api_role")) if row else False
            has_worker_role = bool(row.get("has_worker_role")) if row else False
            if self._role == "api" and (role_name == "nexus_worker_login" or has_worker_role):
                raise RuntimeError(
                    f"API process cannot connect using worker database identity '{role_name}'."
                )
            if self._role == "worker" and (role_name == "nexus_api_login" or has_api_role):
                raise RuntimeError(
                    f"Worker process cannot connect using API database identity '{role_name}'."
                )
            return role_name

    @asynccontextmanager
    async def unit_of_work(
        self,
        *,
        actor_user_id: UUID | None = None,
        actor_role: str | None = None,
        actor_scope: str | None = None,
        actor_customer_id: str | None = None,
        is_worker: bool = False,
    ) -> AsyncIterator["PostgresUnitOfWork"]:
        """Yield an explicit transactional UnitOfWork (commits on success, rolls back on error)."""
        if is_worker and self._role != "worker":
            raise PermissionError(
                "API database connection cannot assume worker actor context."
            )
        async with self._pool.connection() as conn:
            uow = PostgresUnitOfWork(conn, schema=self._schema)
            try:
                if (
                    actor_user_id is not None
                    or actor_role is not None
                    or actor_scope is not None
                    or actor_customer_id is not None
                    or is_worker
                ):
                    await uow.set_actor_context(
                        actor_user_id=actor_user_id,
                        actor_role=actor_role,
                        actor_scope=actor_scope,
                        actor_customer_id=actor_customer_id,
                        is_worker=is_worker,
                    )
                yield uow
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise


class PostgresUnitOfWork:
    """Single-connection transactional boundary with durable fencing-token allocation."""

    def __init__(self, conn: AsyncConnection[Any], *, schema: str = "agent_system") -> None:
        self._conn = conn
        self._schema = validate_safe_schema_name(schema)

    @property
    def conn(self) -> AsyncConnection[Any]:
        """Return the underlying transactional AsyncConnection."""
        return self._conn

    @property
    def schema(self) -> str:
        """Return validated target schema name."""
        return self._schema

    async def set_actor_context(
        self,
        *,
        actor_user_id: UUID | None = None,
        actor_role: str | None = None,
        actor_scope: str | None = None,
        actor_customer_id: str | None = None,
        is_worker: bool = False,
    ) -> None:
        """Propagate transaction-local identity & JWT claims (is_local=true for pooler safety)."""
        if actor_role is not None and actor_role not in {
            "admin",
            "business_analyst",
            "risk_analyst",
            "customer",
            "unassigned",
        }:
            raise ValueError(f"Unsupported actor_role '{actor_role}'.")
        sub_str = str(actor_user_id) if actor_user_id is not None else ""
        jwt_role = "authenticated" if sub_str else ""
        jwt_claims = (
            json.dumps({"sub": sub_str, "role": jwt_role}, separators=(",", ":"))
            if sub_str
            else ""
        )
        await self._conn.execute(
            """
            SELECT
                set_config('nexus.actor_user_id', %s, true),
                set_config('nexus.actor_role', %s, true),
                set_config('nexus.actor_scope', %s, true),
                set_config('nexus.actor_customer_id', %s, true),
                set_config('nexus.is_worker', %s, true)
            """,
            (
                sub_str,
                actor_role or "",
                actor_scope or "",
                actor_customer_id or "",
                "true" if is_worker else "false",
            ),
        )
        await self._conn.execute(
            """
            SELECT
                set_config('request.jwt.claim.sub', %s, true),
                set_config('request.jwt.claim.role', %s, true),
                set_config('request.jwt.claims', %s, true)
            """,
            (sub_str, jwt_role, jwt_claims),
        )

    async def allocate_fencing_token(self) -> int:
        """Allocate a strictly monotonic fencing token from <schema>.fencing_token_seq."""
        seq_name = f"{self._schema}.fencing_token_seq"
        cur = await self._conn.execute(
            sql.SQL("SELECT nextval({seq}) AS token").format(seq=sql.Literal(seq_name))
        )
        row = await cur.fetchone()
        if row is None or "token" not in row:
            raise RuntimeError("Failed to allocate fencing token from PostgreSQL sequence.")
        return int(row["token"])
