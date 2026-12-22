"""Approved fraud investigation data provider routed through ApprovedToolGateway."""

from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from src.identity.models import DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest, ToolOperation
from src.tools.gateway import ApprovedToolGateway, ToolFetcher

_SHERLOCK_TX_FIELDS: tuple[str, ...] = (
    "transaction_id",
    "customer_id",
    "merchant_id",
    "amount",
    "currency",
    "category",
    "timestamp",
    "status",
)

_SHERLOCK_ALERT_FIELDS: tuple[str, ...] = (
    "alert_id",
    "customer_id",
    "transaction_id",
    "severity",
    "indicator_type",
    "status",
    "created_at",
)


class FraudDataProvider(Protocol):
    """Replaceable provider interface for SHERLOCK transaction and alert retrieval."""

    @property
    def data_source(self) -> str: ...

    @property
    def is_mock(self) -> bool: ...

    async def fetch_transactions(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        customer_ids: tuple[str | UUID, ...],
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
    ) -> list[dict[str, Any]]: ...

    async def fetch_fraud_alerts(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        customer_ids: tuple[str | UUID, ...],
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
    ) -> list[dict[str, Any]]: ...


class SyntheticFraudFixtureSource:
    """Deterministic synthetic baseline + anomaly fixture for Phase 5 testing."""

    def __init__(self, reference_now: datetime | None = None) -> None:
        self._now = reference_now or datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    async def fetch_transactions(
        self, customer_ids: tuple[str | UUID, ...], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        _ = fields
        cid = str(customer_ids[0]) if customer_ids else "unknown"
        now = self._now
        return [
            # Historical baseline (before 30d cutoff)
            {
                "transaction_id": f"tx-{cid[:6]}-base1",
                "customer_id": cid,
                "merchant_id": "fresh_market",
                "amount": "-85.00",
                "currency": "USD",
                "category": "groceries",
                "timestamp": (now - timedelta(days=45)).isoformat(),
                "status": "settled",
            },
            {
                "transaction_id": f"tx-{cid[:6]}-base2",
                "customer_id": cid,
                "merchant_id": "city_power",
                "amount": "-115.00",
                "currency": "USD",
                "category": "utilities",
                "timestamp": (now - timedelta(days=35)).isoformat(),
                "status": "settled",
            },
            # Recent unusual amount + new merchant + off-hours UTC
            {
                "transaction_id": f"tx-{cid[:6]}-anom1",
                "customer_id": cid,
                "merchant_id": "luxury_electronics_intl",
                "amount": "-950.00",
                "currency": "USD",
                "category": "electronics",
                "timestamp": (now - timedelta(days=1)).replace(hour=2, minute=15).isoformat(),
                "status": "settled",
            },
        ]

    async def fetch_fraud_alerts(
        self, customer_ids: tuple[str | UUID, ...], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        _ = fields
        cid = str(customer_ids[0]) if customer_ids else "unknown"
        return [
            {
                "alert_id": f"al-{cid[:6]}-01",
                "customer_id": cid,
                "transaction_id": f"tx-{cid[:6]}-anom1",
                "severity": "medium",
                "indicator_type": "amount_spike_and_off_hours",
                "status": "open",
                "created_at": (self._now - timedelta(hours=12)).isoformat(),
            }
        ]


class GatewayFraudDataProvider:
    """FraudDataProvider enforcing PermissionEngine + ApprovedToolGateway."""

    def __init__(
        self,
        *,
        permission_engine: PermissionEngine,
        tool_registry: dict[str, ToolFetcher] | None = None,
        data_source: str = "synthetic_fixture",
        is_mock: bool = True,
    ) -> None:
        self._data_source = data_source
        self._is_mock = is_mock
        if tool_registry is None:
            fixture = SyntheticFraudFixtureSource()
            tool_registry = {
                "get_transaction_history": fixture.fetch_transactions,
                "get_fraud_alerts": fixture.fetch_fraud_alerts,
            }
        self._gateway = ApprovedToolGateway(
            permission_engine=permission_engine,
            tool_registry=tool_registry,
        )

    @property
    def data_source(self) -> str:
        return self._data_source

    @property
    def is_mock(self) -> bool:
        return self._is_mock

    async def fetch_transactions(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        customer_ids: tuple[str | UUID, ...],
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
    ) -> list[dict[str, Any]]:
        _ = DataScope  # scope enforcement is handled inside PermissionEngine
        return await self._gateway.invoke(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_transaction_history",
                operation=ToolOperation.INVESTIGATE,
                customer_ids=customer_ids,
                requested_fields=_SHERLOCK_TX_FIELDS,
                purpose="SHERLOCK authorized transaction anomaly investigation",
                scoped_customer_ids=scoped_customer_ids,
            ),
        )

    async def fetch_fraud_alerts(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        customer_ids: tuple[str | UUID, ...],
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
    ) -> list[dict[str, Any]]:
        fields = (
            _SHERLOCK_ALERT_FIELDS
            if self._is_mock
            else (
                "alert_id",
                "customer_id",
                "transaction_id",
                "fraud_type",
                "rule_triggered",
                "alert_status",
                "loss_amount_inr",
                "alert_date",
            )
        )
        return await self._gateway.invoke(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_fraud_alerts",
                operation=ToolOperation.INVESTIGATE,
                customer_ids=customer_ids,
                requested_fields=fields,
                purpose="SHERLOCK authorized fraud alert investigation",
                scoped_customer_ids=scoped_customer_ids,
            ),
        )
