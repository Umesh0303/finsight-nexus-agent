"""Tests for Milestone 1 migration security remediation (MED-MIG-01/02, LOW-MIG-01/02)."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from src.data_access.postgres_repos import PostgresVerificationRepository
from src.data_access.test_safety import render_milestone1_migration_sql
from src.execution.schemas import VerificationResult, VerificationStatus
from src.execution.verifier import VerificationRecord

_MIGRATION_PATH = Path("migrations/0001_milestone1_agent_system_core.sql")
_ROLLBACK_PATH = Path("scripts/db/rollback_agent_system.sql")


class _FakeCursor:
    def __init__(self, row: dict[str, Any] | None) -> None:
        self._row = row

    async def fetchone(self) -> dict[str, Any] | None:
        return self._row


class _FakeConn:
    def __init__(self, responses: list[dict[str, Any] | None]) -> None:
        self._responses = list(responses)
        self.queries: list[str] = []

    async def execute(self, query: Any, params: Any = None) -> _FakeCursor:
        self.queries.append(str(query))
        row = self._responses.pop(0) if self._responses else None
        return _FakeCursor(row)


class _FakeUow:
    def __init__(self, conn: _FakeConn) -> None:
        self.conn = conn


class _FakeDb:
    schema = "agent_system"

    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    @asynccontextmanager
    async def unit_of_work(self) -> Any:
        yield _FakeUow(self._conn)


def test_migration_has_transaction_wrapper_search_path_and_revokes() -> None:
    sql_text = _MIGRATION_PATH.read_text(encoding="utf-8")
    lines = [line.strip().upper() for line in sql_text.splitlines() if line.strip()]
    assert "BEGIN;" in lines
    assert lines[-1] == "COMMIT;"
    assert "SET search_path = ''" in sql_text
    assert "REVOKE ALL ON SCHEMA agent_system FROM PUBLIC;" in sql_text
    assert "rolname = 'anon'" in sql_text
    assert "rolname = 'authenticated'" in sql_text


def test_rollback_is_schema_scoped_and_refuses_external_dependencies() -> None:
    sql_text = _ROLLBACK_PATH.read_text(encoding="utf-8")
    statements = [
        line.strip()
        for line in sql_text.splitlines()
        if line.strip().upper().startswith("DROP ")
    ]

    assert "BEGIN;" in sql_text.splitlines()
    assert "COMMIT;" in sql_text.splitlines()
    assert statements
    assert all("agent_system" in statement for statement in statements)
    assert all("CASCADE" not in statement.upper() for statement in statements)
    assert "DROP SCHEMA IF EXISTS agent_system RESTRICT;" in statements


def test_render_migration_strips_outer_transaction_and_isolates_schema() -> None:
    rendered = render_milestone1_migration_sql(
        migration_path=_MIGRATION_PATH,
        schema="agent_system_test",
    )
    stripped_lines = [line.strip().upper() for line in rendered.splitlines()]
    assert "BEGIN;" not in stripped_lines
    assert "COMMIT;" not in stripped_lines
    assert "agent_system_test.audit_logs" in rendered
    assert "REVOKE ALL ON SCHEMA agent_system_test FROM PUBLIC;" in rendered


async def test_verification_repository_save_uses_on_conflict_idempotently() -> None:
    now = datetime.now(UTC)
    exec_id = uuid4()
    action_id = uuid4()
    record = VerificationRecord(
        verification_id=uuid4(),
        action_id=action_id,
        execution_id=exec_id,
        idempotency_key="idem-ver-1",
        payload_hash="a" * 64,
        result=VerificationResult(
            action_id=action_id,
            execution_id=exec_id,
            verification_status=VerificationStatus.VERIFIED,
            checks_passed=["status_succeeded"],
            checks_failed=[],
            details="verified",
            checked_at=now,
        ),
    )

    # Case 1: Fresh insert succeeds via RETURNING verification_id
    conn1 = _FakeConn(responses=[{"verification_id": record.verification_id}])
    repo1 = PostgresVerificationRepository(_FakeDb(conn1))  # type: ignore[arg-type]
    await repo1.save(record)
    assert "ON CONFLICT (execution_id) DO NOTHING" in conn1.queries[0]
    assert len(conn1.queries) == 1

    # Case 2: Concurrent duplicate (ON CONFLICT returns None) -> matching row returns idempotently
    conn2 = _FakeConn(
        responses=[
            None,
            {
                "action_id": action_id,
                "payload_hash": "a" * 64,
                "verification_status": VerificationStatus.VERIFIED.value,
            },
        ]
    )
    repo2 = PostgresVerificationRepository(_FakeDb(conn2))  # type: ignore[arg-type]
    await repo2.save(record)
    assert len(conn2.queries) == 2

    # Case 3: Concurrent conflict (different payload_hash) raises ValueError
    conn3 = _FakeConn(
        responses=[
            None,
            {
                "action_id": action_id,
                "payload_hash": "b" * 64,
                "verification_status": VerificationStatus.VERIFIED.value,
            },
        ]
    )
    repo3 = PostgresVerificationRepository(_FakeDb(conn3))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Conflicting verification record"):
        await repo3.save(record)
