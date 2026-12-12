"""Approved schema-bound tool gateway enforcing PermissionEngine on every call."""

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from src.identity.models import IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest

ToolFetcher = Callable[[tuple[UUID, ...], tuple[str, ...]], Awaitable[list[dict[str, Any]]]]


class ApprovedToolGateway:
    """Single mandatory entry point for agent data tool execution (no bypass)."""

    def __init__(
        self,
        *,
        permission_engine: PermissionEngine,
        tool_registry: dict[str, ToolFetcher],
    ) -> None:
        self._permission_engine = permission_engine
        self._tool_registry = tool_registry

    async def invoke(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        data_request: CustomerDataRequest,
    ) -> list[dict[str, Any]]:
        """Authorize via PermissionEngine first, then invoke registered backend fetcher."""
        fetcher = self._tool_registry.get(data_request.tool_name)
        if fetcher is None:
            # Still route through PermissionEngine so denial is audited consistently
            await self._permission_engine.authorize_data_request(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
            )
            return []

        return await self._permission_engine.execute_authorized(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=data_request,
            fetcher=fetcher,
        )
