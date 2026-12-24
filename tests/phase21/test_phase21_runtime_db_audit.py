"""Phase 21 tests: transaction-local actor context, pool reuse isolation, and secret masking."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase, PostgresUnitOfWork
from src.identity.models import DashboardRole, UserProfileRecord, normalize_profile_role
from src.worker import NexusBackgroundWorker


@pytest.mark.asyncio
async def test_unit_of_work_sets_transaction_local_context_and_resets_between_users() -> None:
    """Verify set_config(..., true) is transaction-local and resets across pooled reuse."""
    executed: list[tuple[str, Any]] = []
    lifecycle: list[str] = []

    class _FakeConn:
        async def execute(self, query: Any, params: Any = None) -> Any:
            executed.append((str(query), params))
            return None

        async def commit(self) -> None:
            lifecycle.append("commit")

        async def rollback(self) -> None:
            lifecycle.append("rollback")

    class _FakePool:
        def __init__(self) -> None:
            self._conn = _FakeConn()

        @asynccontextmanager
        async def connection(self) -> Any:
            yield self._conn

    db = PostgresDatabase(
        Settings(_env_file=None, database_url=SecretStr("postgresql://nexus_api_login:pw@h:5432/db"))
    )
    db._pool = _FakePool()  # type: ignore[assignment]

    user_a = uuid4()
    user_b = uuid4()

    # Transaction 1: User A (risk_analyst)
    async with db.unit_of_work(
        actor_user_id=user_a,
        actor_role="risk_analyst",
        actor_scope="risk_scope",
        actor_customer_id="CUST00001234",
        is_worker=False,
    ):
        pass

    # Transaction 2: Reused pooled connection for User B (business_analyst)
    async with db.unit_of_work(
        actor_user_id=user_b,
        actor_role="business_analyst",
        actor_scope="business_scope",
        is_worker=False,
    ):
        pass

    assert lifecycle == ["commit", "commit"]
    # Every set_config call must use is_local=true (3rd arg = true in SQL)
    nexus_calls = [c for c in executed if "nexus.actor_user_id" in c[0]]
    assert len(nexus_calls) == 2
    assert "true" in nexus_calls[0][0]
    assert nexus_calls[0][1] == (
        str(user_a),
        "risk_analyst",
        "risk_scope",
        "CUST00001234",
        "false",
    )
    assert nexus_calls[1][1] == (
        str(user_b),
        "business_analyst",
        "business_scope",
        "",
        "false",
    )


@pytest.mark.asyncio
async def test_unit_of_work_rolls_back_on_error_and_rejects_arbitrary_role() -> None:
    lifecycle: list[str] = []

    class _FakeConn:
        async def execute(self, query: Any, params: Any = None) -> Any:
            _ = (query, params)
            return None

        async def commit(self) -> None:
            lifecycle.append("commit")

        async def rollback(self) -> None:
            lifecycle.append("rollback")

    class _FakePool:
        @asynccontextmanager
        async def connection(self) -> Any:
            yield _FakeConn()

    db = PostgresDatabase(
        Settings(_env_file=None, database_url=SecretStr("postgresql://nexus_api_login:pw@h:5432/db"))
    )
    db._pool = _FakePool()  # type: ignore[assignment]

    with pytest.raises(ValueError, match="Unsupported actor_role"):
        async with db.unit_of_work(actor_role="superuser"):
            pass
    assert lifecycle == ["rollback"]

    uow = PostgresUnitOfWork(_FakeConn())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unsupported actor_role"):
        await uow.set_actor_context(actor_role="service_role")


def test_database_urls_and_passwords_are_masked_in_settings() -> None:
    secret_dsn = "postgresql://nexus_api_login:SuperSecretPassword123!@db.example.co:6543/postgres"
    settings = Settings(_env_file=None, database_url=SecretStr(secret_dsn))
    assert "SuperSecretPassword123!" not in repr(settings)
    assert "SuperSecretPassword123!" not in str(settings)


@pytest.mark.asyncio
async def test_worker_revalidation_normalizes_risk_fraud_analyst_alias() -> None:
    uid = uuid4()

    class _FakeProfileReader:
        async def read_profile_status(self, *, user_id: Any) -> UserProfileRecord | None:
            return UserProfileRecord(
                user_id=user_id,
                role="RISK_FRAUD_ANALYST",
                account_status="active",
            )

    settings = Settings(_env_file=None, database_url=SecretStr("postgresql://u:p@h:5432/db"))
    db = PostgresDatabase(settings, role="worker")
    worker = NexusBackgroundWorker(
        settings=settings,
        db=db,
        task_repo=None,  # type: ignore[arg-type]
        audit_service=None,  # type: ignore[arg-type]
        orchestrator=None,  # type: ignore[arg-type]
        profile_reader=_FakeProfileReader(),
    )
    ctx = await worker._revalidate_task_identity(
        user_id=uid,
        expected_role="risk_analyst",
        request_id="req-worker-alias",
    )
    assert ctx is not None
    assert ctx.role == DashboardRole.RISK_ANALYST
    assert normalize_profile_role("RISK_FRAUD_ANALYST") == DashboardRole.RISK_ANALYST
