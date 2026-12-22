"""Approved business intelligence data provider routed through ApprovedToolGateway."""

from typing import Any, Protocol
from uuid import UUID

from src.identity.models import IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest, ToolOperation
from src.tools.gateway import ApprovedToolGateway, ToolFetcher

_MERCHANT_ANALYTICS_FIELDS: tuple[str, ...] = (
    "merchant_id",
    "merchant_name",
    "category",
    "total_volume",
    "tx_count",
)

_SEGMENT_FIELDS: tuple[str, ...] = (
    "segment_name",
    "customer_count",
    "avg_spend",
)


class BusinessDataProvider(Protocol):
    """Replaceable provider interface for ATLAS merchant & segment retrieval."""

    @property
    def data_source(self) -> str: ...

    @property
    def is_mock(self) -> bool: ...

    async def fetch_merchant_analytics(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
    ) -> list[dict[str, Any]]: ...

    async def fetch_customer_segmentation(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
    ) -> list[dict[str, Any]]: ...


class SyntheticAtlasFixtureSource:
    """Deterministic synthetic merchant & segment fixtures for Phase 6 testing."""

    async def fetch_merchant_analytics(
        self, customer_ids: tuple[str | UUID, ...], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        _ = (customer_ids, fields)
        return [
            {
                "merchant_id": "merch-001",
                "merchant_name": "Fresh Market Co",
                "category": "groceries",
                "total_volume": "148500.00",
                "tx_count": 1920,
            },
            {
                "merchant_id": "merch-002",
                "merchant_name": "Metro Transit & Mobility",
                "category": "transport",
                "total_volume": "64200.50",
                "tx_count": 3150,
            },
            {
                "merchant_id": "merch-003",
                "merchant_name": "Apex Electronics",
                "category": "electronics",
                "total_volume": "92300.75",
                "tx_count": 410,
            },
        ]

    async def fetch_customer_segmentation(
        self, customer_ids: tuple[str | UUID, ...], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        _ = (customer_ids, fields)
        return [
            {
                "segment_name": "mass_affluent",
                "customer_count": 420,
                "avg_spend": "2450.00",
            },
            {
                "segment_name": "everyday_essentials",
                "customer_count": 1150,
                "avg_spend": "780.50",
            },
            {
                "segment_name": "digital_first",
                "customer_count": 680,
                "avg_spend": "1320.25",
            },
        ]


class GatewayAtlasDataProvider:
    """BusinessDataProvider enforcing PermissionEngine + ApprovedToolGateway."""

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
            fixture = SyntheticAtlasFixtureSource()
            tool_registry = {
                "get_merchant_analytics": fixture.fetch_merchant_analytics,
                "get_customer_segmentation": fixture.fetch_customer_segmentation,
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

    async def fetch_merchant_analytics(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
    ) -> list[dict[str, Any]]:
        return await self._gateway.invoke(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_merchant_analytics",
                operation=ToolOperation.AGGREGATE,
                customer_ids=(),
                requested_fields=_MERCHANT_ANALYTICS_FIELDS,
                purpose="ATLAS authorized merchant performance & volume analytics",
            ),
        )

    async def fetch_customer_segmentation(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
    ) -> list[dict[str, Any]]:
        return await self._gateway.invoke(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_customer_segmentation",
                operation=ToolOperation.AGGREGATE,
                customer_ids=(),
                requested_fields=_SEGMENT_FIELDS,
                purpose="ATLAS authorized aggregate customer segmentation analytics",
            ),
        )
