"""Tests for Phase 15 live read-only data gateway and orchestrator wiring."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.live_tool_fetchers import PostgresReadOnlyToolSource
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, IdentityContext
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import TaskStatus


class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def fetchall(self) -> list[dict[str, Any]]:
        return self._rows


class _FakeConn:
    def __init__(self, cid: Any) -> None:
        self.queries: list[str] = []
        self._cid = cid
        self._now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    async def execute(self, query: Any, params: Any = None) -> _FakeCursor:
        q = (query.as_string(None) if hasattr(query, "as_string") else str(query)).replace('"', "")
        self.queries.append(q)
        if "gw_get_account_balances" in q:
            return _FakeCursor(
                [
                    {
                        "account_id": str(uuid4()),
                        "customer_id": str(self._cid),
                        "account_type": "checking",
                        "balance": "12000.00",
                        "currency": "USD",
                        "status": "active",
                    }
                ]
            )
        if "gw_get_transaction_history" in q:
            return _FakeCursor(
                [
                    {
                        "transaction_id": str(uuid4()),
                        "customer_id": str(self._cid),
                        "merchant_id": "merch-live-1",
                        "amount": "-150.00",
                        "currency": "USD",
                        "category": "utilities",
                        "timestamp": self._now,
                        "status": "settled",
                    }
                ]
            )
        if "gw_get_fraud_alerts" in q:
            return _FakeCursor(
                [
                    {
                        "alert_id": str(uuid4()),
                        "customer_id": str(self._cid),
                        "transaction_id": str(uuid4()),
                        "severity": "medium",
                        "indicator_type": "velocity_spike",
                        "status": "open",
                        "created_at": self._now,
                    }
                ]
            )
        if "gw_get_merchant_analytics" in q:
            return _FakeCursor(
                [
                    {
                        "merchant_id": "merch-live-1",
                        "merchant_name": "Live Merchant",
                        "category": "utilities",
                        "total_volume": "50000.00",
                        "tx_count": 400,
                    }
                ]
            )
        if "gw_get_customer_segmentation" in q:
            return _FakeCursor(
                [
                    {
                        "segment_name": "affluent",
                        "customer_count": 120,
                        "avg_spend": "3200.00",
                    }
                ]
            )
        return _FakeCursor([])


class _FakeDB:
    schema = "agent_system"

    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    @asynccontextmanager
    async def unit_of_work(self, **_kwargs: Any) -> Any:
        yield type("UOW", (), {"conn": self._conn})()


@pytest.mark.asyncio
async def test_live_tool_source_enforces_read_only_and_column_allowlist() -> None:
    cid = uuid4()
    conn = _FakeConn(cid)
    admin_identity = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        account_status="active",
        request_id="req-tool-1",
        authorized_scope=ROLE_TO_SCOPE[DashboardRole.ADMIN],
    )
    source = PostgresReadOnlyToolSource(_FakeDB(conn), identity=admin_identity)  # type: ignore[arg-type]

    rows = await source.fetch_accounts((cid,), ("account_id", "account_type", "currency", "status"))
    assert len(rows) == 1
    assert rows[0]["account_type"] == "checking"
    assert "SET TRANSACTION READ ONLY" in conn.queries
    assert any("gw_get_account_balances" in q for q in conn.queries)

    with pytest.raises(ValueError, match="Disallowed column projection"):
        await source.fetch_accounts((cid,), ("balance",))
    with pytest.raises(ValueError, match="Disallowed column projection"):
        await source.fetch_accounts((cid,), ("password_hash",))


@pytest.mark.asyncio
async def test_orchestrator_live_mode_fails_closed_without_db_and_sets_is_mock_false() -> None:
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    live_settings = Settings(_env_file=None, enable_live_agent_data=True)

    with pytest.raises(RuntimeError, match="enable_live_agent_data=True"):
        NexusOrchestrator(permission_engine=perm, settings=live_settings, postgres_db=None)

    cid = uuid4()
    conn = _FakeConn(cid)
    orch = NexusOrchestrator(
        permission_engine=perm,
        settings=live_settings,
        postgres_db=_FakeDB(conn),  # type: ignore[arg-type]
    )
    admin_identity = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        account_status="active",
        request_id="req-live-1",
        authorized_scope=ROLE_TO_SCOPE[DashboardRole.ADMIN],
    )
    status, _plan, result, _error = await orch.run_task(
        task_id=uuid4(),
        identity=admin_identity,
        query="Analyze account balances and fraud alerts",
        customer_id=cid,
    )
    assert status == TaskStatus.COMPLETED
    assert result is not None
    assert result.contains_mock_data is False
    assert set(result.data_sources.values()) == {"supabase_rls"}

    # Unsupported ATLAS live analytics fails closed (never falls back to synthetic fixtures)
    atlas_status, _atlas_plan, atlas_result, _atlas_error = await orch.run_task(
        task_id=uuid4(),
        identity=admin_identity,
        query="Analyze merchant trends and customer segments",
        customer_id=cid,
    )
    assert atlas_status == TaskStatus.FAILED
    assert atlas_result is not None
    assert atlas_result.contains_mock_data is False
    assert any(a.value == "atlas" for a in atlas_result.failed_agents)


def test_m3_sql_gateway_migration_uses_security_invoker_and_revokes_public() -> None:
    sql_text = Path("migrations/0003_milestone3_readonly_data_gateway.sql").read_text(
        encoding="utf-8"
    )
    assert "SECURITY INVOKER" in sql_text
    assert "SECURITY DEFINER" not in sql_text
    assert "SET search_path = ''" in sql_text
    assert "gw_get_merchant_analytics" not in sql_text
    assert "gw_get_customer_segmentation" not in sql_text
    for fn in (
        "gw_get_account_balances(TEXT)",
        "gw_get_transaction_history(TEXT)",
        "gw_get_fraud_alerts(TEXT)",
    ):
        assert f"REVOKE ALL ON FUNCTION agent_system.{fn} FROM PUBLIC;" in sql_text
        assert (
            f"GRANT EXECUTE ON FUNCTION agent_system.{fn} TO nexus_api_role, nexus_worker_role;"
            in sql_text
        )
