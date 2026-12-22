"""Approved financial data provider routed strictly through ApprovedToolGateway."""

from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from src.identity.models import DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest, ToolOperation
from src.tools.gateway import ApprovedToolGateway, ToolFetcher

_ACCOUNT_FIELDS_BY_SCOPE: dict[DataScope, tuple[str, ...]] = {
    DataScope.ADMIN_SCOPE: (
        "account_id",
        "customer_id",
        "account_type",
        "balance",
        "currency",
        "status",
    ),
    DataScope.RISK_SCOPE: (
        "account_id",
        "customer_id",
        "account_type",
        "balance",
        "currency",
        "status",
    ),
    DataScope.BUSINESS_SCOPE: ("account_type", "balance", "currency"),
}

_TX_FIELDS_BY_SCOPE: dict[DataScope, tuple[str, ...]] = {
    DataScope.ADMIN_SCOPE: (
        "transaction_id",
        "customer_id",
        "merchant_id",
        "amount",
        "currency",
        "category",
        "timestamp",
        "status",
    ),
    DataScope.RISK_SCOPE: (
        "transaction_id",
        "customer_id",
        "merchant_id",
        "amount",
        "currency",
        "category",
        "timestamp",
        "status",
    ),
    DataScope.BUSINESS_SCOPE: ("merchant_id", "amount", "currency", "category", "timestamp"),
}


class FinancialDataProvider(Protocol):
    """Replaceable provider interface for FINN account & transaction retrieval."""

    @property
    def data_source(self) -> str: ...

    @property
    def is_mock(self) -> bool: ...

    async def fetch_accounts(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        customer_ids: tuple[str | UUID, ...],
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
    ) -> list[dict[str, Any]]: ...

    async def fetch_transactions(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        customer_ids: tuple[str | UUID, ...],
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
    ) -> list[dict[str, Any]]: ...


class SyntheticFinancialFixtureSource:
    """Deterministic synthetic financial records for Phase 4 testing (non-production)."""

    def __init__(self, reference_now: datetime | None = None) -> None:
        self._now = reference_now or datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    async def fetch_accounts(
        self, customer_ids: tuple[str | UUID, ...], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        _ = fields
        cid = str(customer_ids[0]) if customer_ids else "unknown"
        return [
            {
                "account_id": f"acc-chk-{cid[:8]}",
                "customer_id": cid,
                "account_type": "checking",
                "balance": "4250.50",
                "currency": "USD",
                "status": "active",
            },
            {
                "account_id": f"acc-sav-{cid[:8]}",
                "customer_id": cid,
                "account_type": "savings",
                "balance": "12500.00",
                "currency": "USD",
                "status": "active",
            },
        ]

    async def fetch_transactions(
        self, customer_ids: tuple[str | UUID, ...], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        _ = fields
        cid = str(customer_ids[0]) if customer_ids else "unknown"
        now = self._now
        return [
            {
                "transaction_id": f"tx-{cid[:6]}-001",
                "customer_id": cid,
                "merchant_id": "employer_payroll",
                "amount": "3200.00",
                "currency": "USD",
                "category": "income",
                "timestamp": (now - timedelta(days=5)).isoformat(),
                "status": "settled",
            },
            {
                "transaction_id": f"tx-{cid[:6]}-002",
                "customer_id": cid,
                "merchant_id": "fresh_market",
                "amount": "-245.40",
                "currency": "USD",
                "category": "groceries",
                "timestamp": (now - timedelta(days=3)).isoformat(),
                "status": "settled",
            },
            {
                "transaction_id": f"tx-{cid[:6]}-003",
                "customer_id": cid,
                "merchant_id": "city_power",
                "amount": "-120.00",
                "currency": "USD",
                "category": "utilities",
                "timestamp": (now - timedelta(days=2)).isoformat(),
                "status": "settled",
            },
            {
                "transaction_id": f"tx-{cid[:6]}-004",
                "customer_id": cid,
                "merchant_id": "fresh_market",
                "amount": "-180.00",
                "currency": "USD",
                "category": "groceries",
                "timestamp": (now - timedelta(days=35)).isoformat(),
                "status": "settled",
            },
        ]


class GatewayFinancialDataProvider:
    """FinancialDataProvider enforcing PermissionEngine + ApprovedToolGateway."""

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
            fixture = SyntheticFinancialFixtureSource()
            tool_registry = {
                "get_account_balances": fixture.fetch_accounts,
                "get_transaction_history": fixture.fetch_transactions,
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

    async def fetch_accounts(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        customer_ids: tuple[str | UUID, ...],
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
    ) -> list[dict[str, Any]]:
        if self._is_mock:
            fields = _ACCOUNT_FIELDS_BY_SCOPE.get(
                agent_ctx.effective_scope, ("account_type", "balance", "currency")
            )
        elif agent_ctx.effective_scope == DataScope.BUSINESS_SCOPE:
            fields = ("account_type", "currency", "status")
        else:
            fields = (
                "account_id",
                "customer_id",
                "account_type",
                "branch_city",
                "open_date",
                "currency",
                "status",
            )
        return await self._gateway.invoke(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_account_balances",
                operation=ToolOperation.ANALYZE,
                customer_ids=customer_ids,
                requested_fields=fields,
                purpose="FINN authorized account balance analysis",
                scoped_customer_ids=scoped_customer_ids,
            ),
        )

    async def fetch_transactions(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        customer_ids: tuple[str | UUID, ...],
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
    ) -> list[dict[str, Any]]:
        fields = _TX_FIELDS_BY_SCOPE.get(
            agent_ctx.effective_scope,
            ("merchant_id", "amount", "currency", "category", "timestamp"),
        )
        return await self._gateway.invoke(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_transaction_history",
                operation=ToolOperation.ANALYZE,
                customer_ids=customer_ids,
                requested_fields=fields,
                purpose="FINN authorized transaction & spending analysis",
                scoped_customer_ids=scoped_customer_ids,
            ),
        )
