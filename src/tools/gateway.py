"""Approved schema-bound tool gateway enforcing PermissionEngine on every call."""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any
from uuid import UUID

from src.identity.models import IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest

ToolFetcher = Callable[[tuple[UUID, ...], tuple[str, ...]], Awaitable[list[dict[str, Any]]]]

_ACTIVE_GATEWAY_IDENTITY: ContextVar[IdentityContext | None] = ContextVar(
    "active_gateway_identity", default=None
)


def get_active_gateway_identity() -> IdentityContext | None:
    """Return the coroutine-local verified IdentityContext bound by ApprovedToolGateway."""
    return _ACTIVE_GATEWAY_IDENTITY.get()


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

        token = _ACTIVE_GATEWAY_IDENTITY.set(identity)
        try:
            return await self._permission_engine.execute_authorized(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                fetcher=fetcher,
            )
        finally:
            _ACTIVE_GATEWAY_IDENTITY.reset(token)
