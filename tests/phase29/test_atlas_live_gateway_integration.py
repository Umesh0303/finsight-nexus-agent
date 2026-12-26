"""Phase 29.6 unit tests for ATLAS live aggregate gateway integration."""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr
from src.agents.atlas.agent import AtlasAgent
from src.agents.atlas.data_provider import (
    _MERCHANT_ANALYTICS_FIELDS,
    _SEGMENT_FIELDS,
    GatewayAtlasDataProvider,
)
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import SubAgentTaskInput
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase
from src.data_access.live_tool_fetchers import PostgresReadOnlyToolSource
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName


class _FakeCursor:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    async def fetchall(self) -> list[Any]:
        return list(self._rows)


class _FakeConn:
    def __init__(
        self,
        *,
        merchant_rows: list[Any] | None = None,
        segment_rows: list[Any] | None = None,
        raise_exc: Exception | None = None,
    ) -> None:
        self.merchant_rows = merchant_rows if merchant_rows is not None else [
            {
                "merchant_id": "M-101",
                "merchant_name": "Fresh Mart",
                "category": "groceries",
                "total_volume": Decimal("125000.5"),
                "tx_count": 420,
            }
        ]
        self.segment_rows = segment_rows if segment_rows is not None else [
            {
                "segment_name": "mass_affluent",
                "customer_count": 120,
                "avg_spend": Decimal("2450.00"),
            }
        ]
        self.raise_exc = raise_exc
        self.executed: list[tuple[str, Any]] = []

    async def execute(self, query: Any, params: Any = None) -> _FakeCursor:
        q_str = str(query)
        self.executed.append((q_str, params))
        if q_str.startswith("SELECT set_config(") or q_str == "SET TRANSACTION READ ONLY":
            return _FakeCursor([])
        if self.raise_exc is not None:
            raise self.raise_exc
        if "gw_get_merchant_analytics" in q_str:
            return _FakeCursor(self.merchant_rows)
        if "gw_get_customer_segments" in q_str:
            return _FakeCursor(self.segment_rows)
        return _FakeCursor([])

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    @asynccontextmanager
    async def connection(self):  # type: ignore[no-untyped-def]
        yield self._conn


def _make_identity(
    *,
    role: DashboardRole,
    account_status: str = "active",
    scope: DataScope | None = None,
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        authorized_scope=scope if scope is not None else ROLE_TO_SCOPE[role],
        account_status=account_status,
        request_id=str(uuid4()),
    )


def _make_db(conn: _FakeConn) -> PostgresDatabase:
    db = PostgresDatabase(
        Settings(_env_file=None, database_url=SecretStr("postgresql://u:p@localhost:5432/postgres"))
    )
    db._pool = _FakePool(conn)  # type: ignore[assignment]
    return db


@pytest.mark.asyncio
async def test_authorized_admin_executes_atlas_live_gateway() -> None:
    conn = _FakeConn()
    db = _make_db(conn)
    perm = PermissionEngine(audit_service=AuditService())
    admin = _make_identity(role=DashboardRole.ADMIN)
    live_source = PostgresReadOnlyToolSource(db)
    provider = GatewayAtlasDataProvider(
        permission_engine=perm,
        tool_registry=live_source.as_atlas_registry(),
        data_source="supabase_postgres",
        is_mock=False,
    )
    agent = AtlasAgent(permission_engine=perm, data_provider=provider)
    ctx = await perm.authorize_agent(identity=admin, agent=AgentName.ATLAS)
    resp = await agent.execute(
        SubAgentTaskInput(
            task_id=uuid4(),
            target_agent=AgentName.ATLAS,
            objective="Analyze merchant volume and customer segments",
            identity=admin,
        ),
        ctx,
    )
    assert resp.execution_status == "success"
    assert resp.is_mock is False
    assert resp.metrics["total_merchant_volume"] == "125000.50"
    assert resp.metrics["total_merchant_tx_count"] == "420"
    assert resp.structured_payload is not None
    assert resp.structured_payload["data_source"] == "supabase_postgres"
    assert any("gw_get_merchant_analytics" in q for q, _ in conn.executed)
    assert any("gw_get_customer_segments" in q for q, _ in conn.executed)
    assert not any(q == "SET TRANSACTION READ ONLY" for q, _ in conn.executed)


@pytest.mark.asyncio
async def test_authorized_business_analyst_executes_atlas_but_denied_raw_tools() -> None:
    conn = _FakeConn()
    db = _make_db(conn)
    perm = PermissionEngine(audit_service=AuditService())
    biz = _make_identity(role=DashboardRole.BUSINESS_ANALYST)
    live_source = PostgresReadOnlyToolSource(db, identity=biz)

    merchants = await live_source.fetch_merchant_analytics((), _MERCHANT_ANALYTICS_FIELDS)
    segments = await live_source.fetch_customer_segmentation((), _SEGMENT_FIELDS)
    assert merchants[0]["total_volume"] == "125000.50"
    assert segments[0]["avg_spend"] == "2450.00"

    with pytest.raises(PermissionError, match="not permitted"):
        await live_source.fetch_accounts(("CUST-1",), ("account_id",))

    ctx = await perm.authorize_agent(identity=biz, agent=AgentName.ATLAS)
    agent = AtlasAgent(
        permission_engine=perm,
        data_provider=GatewayAtlasDataProvider(
            permission_engine=perm,
            tool_registry=PostgresReadOnlyToolSource(db).as_atlas_registry(),
            data_source="supabase_postgres",
            is_mock=False,
        ),
    )
    resp = await agent.execute(
        SubAgentTaskInput(
            task_id=uuid4(),
            target_agent=AgentName.ATLAS,
            objective="Summarize merchant analytics",
            identity=biz,
        ),
        ctx,
    )
    assert resp.execution_status == "success"
    assert resp.is_mock is False


@pytest.mark.asyncio
async def test_denied_risk_analyst_and_unauthorized_identities() -> None:
    conn = _FakeConn()
    db = _make_db(conn)

    for denied_role in (
        DashboardRole.RISK_ANALYST,
        DashboardRole.CUSTOMER,
        DashboardRole.UNASSIGNED,
    ):
        source = PostgresReadOnlyToolSource(db, identity=_make_identity(role=denied_role))
        with pytest.raises(PermissionError, match="not permitted"):
            await source.fetch_merchant_analytics((), _MERCHANT_ANALYTICS_FIELDS)
        with pytest.raises(PermissionError, match="not permitted"):
            await source.fetch_customer_segmentation((), _SEGMENT_FIELDS)

    # Missing identity fails closed
    anon_source = PostgresReadOnlyToolSource(db, identity=None)
    with pytest.raises(PermissionError, match="Trusted actor IdentityContext"):
        await anon_source.fetch_merchant_analytics((), _MERCHANT_ANALYTICS_FIELDS)

    # Inactive account fails closed
    inactive_source = PostgresReadOnlyToolSource(
        db, identity=_make_identity(role=DashboardRole.ADMIN, account_status="suspended")
    )
    with pytest.raises(PermissionError, match="not active"):
        await inactive_source.fetch_customer_segmentation((), _SEGMENT_FIELDS)

    # Mismatched scope fails closed
    bad_scope_source = PostgresReadOnlyToolSource(
        db,
        identity=_make_identity(role=DashboardRole.BUSINESS_ANALYST, scope=DataScope.ADMIN_SCOPE),
    )
    with pytest.raises(PermissionError, match="authorized_scope"):
        await bad_scope_source.fetch_merchant_analytics((), _MERCHANT_ANALYTICS_FIELDS)


def test_missing_staging_configuration_fails_closed_for_live_data() -> None:
    with pytest.raises(ValueError, match="STAGING_DATABASE_URL"):
        Settings(
            _env_file=None,
            environment="staging",
            persistence_backend="postgres",
            enable_live_agent_data=True,
            staging_environment="staging",
            staging_project_ref="stgtestref1234",
            staging_allowed_db_name="postgres",
            staging_database_url=SecretStr(""),
        )


@pytest.mark.asyncio
async def test_gateway_errors_and_malformed_responses_fail_closed() -> None:
    admin = _make_identity(role=DashboardRole.ADMIN)

    # Customer IDs rejected on aggregate-only ATLAS tools
    valid_source = PostgresReadOnlyToolSource(_make_db(_FakeConn()), identity=admin)
    with pytest.raises(ValueError, match="does not accept customer_ids"):
        await valid_source.fetch_merchant_analytics(("CUST-1",), _MERCHANT_ANALYTICS_FIELDS)

    # Missing required field
    bad_missing = PostgresReadOnlyToolSource(
        _make_db(_FakeConn(merchant_rows=[{"merchant_id": "M-1"}])),
        identity=admin,
    )
    with pytest.raises(ValueError, match="missing required field"):
        await bad_missing.fetch_merchant_analytics((), _MERCHANT_ANALYTICS_FIELDS)

    # k-anonymity < 5 violation rejected in Python normalization
    small_cohort = PostgresReadOnlyToolSource(
        _make_db(
            _FakeConn(
                segment_rows=[
                    {"segment_name": "vip", "customer_count": 4, "avg_spend": "100.00"}
                ]
            )
        ),
        identity=admin,
    )
    with pytest.raises(ValueError, match="minimum threshold"):
        await small_cohort.fetch_customer_segmentation((), _SEGMENT_FIELDS)

    # Malformed numeric value
    bad_numeric = PostgresReadOnlyToolSource(
        _make_db(
            _FakeConn(
                merchant_rows=[
                    {
                        "merchant_id": "M-1",
                        "merchant_name": "Shop",
                        "category": "retail",
                        "total_volume": "not-a-number",
                        "tx_count": 10,
                    }
                ]
            )
        ),
        identity=admin,
    )
    with pytest.raises(ValueError, match="must be numeric"):
        await bad_numeric.fetch_merchant_analytics((), _MERCHANT_ANALYTICS_FIELDS)

    # Database error propagates without fallback
    failing_source = PostgresReadOnlyToolSource(
        _make_db(_FakeConn(raise_exc=RuntimeError("db_gateway_unavailable"))),
        identity=admin,
    )
    with pytest.raises(RuntimeError, match="db_gateway_unavailable"):
        await failing_source.fetch_merchant_analytics((), _MERCHANT_ANALYTICS_FIELDS)


def test_live_data_feature_flag_disabled_uses_synthetic_fixture() -> None:
    perm = PermissionEngine(audit_service=AuditService())
    settings = Settings(_env_file=None, enable_live_agent_data=False)
    orchestrator = NexusOrchestrator(permission_engine=perm, settings=settings, postgres_db=None)
    atlas = orchestrator._execution_manager._adapters[AgentName.ATLAS]  # type: ignore[attr-defined]
    assert atlas._provider.is_mock is True  # type: ignore[attr-defined]
    assert atlas._provider.data_source == "synthetic_fixture"  # type: ignore[attr-defined]
