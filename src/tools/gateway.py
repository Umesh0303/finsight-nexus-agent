"""Approved schema-bound tool gateway enforcing PermissionEngine on every call."""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar, Token
from typing import Any, Literal
from uuid import UUID

from src.audit.models import AuditEventType
from src.identity.models import IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest

ToolFetcher = Callable[[tuple[UUID, ...], tuple[str, ...]], Awaitable[list[dict[str, Any]]]]

_ACTIVE_GATEWAY_IDENTITY: ContextVar[IdentityContext | None] = ContextVar(
    "active_gateway_identity", default=None
)
_ACTIVE_TASK_ID: ContextVar[UUID | None] = ContextVar("active_task_id", default=None)


def get_active_gateway_identity() -> IdentityContext | None:
    """Return the coroutine-local verified IdentityContext bound by ApprovedToolGateway."""
    return _ACTIVE_GATEWAY_IDENTITY.get()


def bind_active_task_id(task_id: UUID | None) -> Token[UUID | None]:
    """Bind the current task_id to coroutine-local context for tool audit attribution."""
    return _ACTIVE_TASK_ID.set(task_id)


def reset_active_task_id(token: Token[UUID | None]) -> None:
    """Reset the coroutine-local task_id context."""
    _ACTIVE_TASK_ID.reset(token)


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

    async def _record_tool_event(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        tool_name: str,
        event_type: AuditEventType,
        access_decision: Literal["ALLOW", "DENY", "INFO"],
        execution_status: str,
        reason_code: str,
    ) -> None:
        audit = getattr(self._permission_engine, "_audit", None)
        if audit is None:
            return
        task_id = _ACTIVE_TASK_ID.get()
        metadata: dict[str, Any] = {
            "agent_name": agent_ctx.agent.value,
            "tool_name": tool_name,
            "execution_status": execution_status,
        }
        if task_id is not None:
            metadata["task_id"] = str(task_id)
        await audit.record(
            request_id=identity.request_id,
            event_type=event_type,
            access_decision=access_decision,
            reason_code=reason_code,
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            metadata=metadata,
        )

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
            await self._record_tool_event(
                identity=identity,
                agent_ctx=agent_ctx,
                tool_name=data_request.tool_name,
                event_type=AuditEventType.TOOL_FAILED,
                access_decision="DENY",
                execution_status="failed",
                reason_code="tool_not_registered",
            )
            return []

        await self._record_tool_event(
            identity=identity,
            agent_ctx=agent_ctx,
            tool_name=data_request.tool_name,
            event_type=AuditEventType.TOOL_INVOKED,
            access_decision="INFO",
            execution_status="running",
            reason_code="tool_invoked",
        )
        token = _ACTIVE_GATEWAY_IDENTITY.set(identity)
        try:
            result = await self._permission_engine.execute_authorized(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                fetcher=fetcher,
            )
            await self._record_tool_event(
                identity=identity,
                agent_ctx=agent_ctx,
                tool_name=data_request.tool_name,
                event_type=AuditEventType.TOOL_COMPLETED,
                access_decision="ALLOW",
                execution_status="completed",
                reason_code="tool_completed",
            )
            return result
        except Exception as exc:
            await self._record_tool_event(
                identity=identity,
                agent_ctx=agent_ctx,
                tool_name=data_request.tool_name,
                event_type=AuditEventType.TOOL_FAILED,
                access_decision="DENY",
                execution_status="failed",
                reason_code=f"tool_failed_{type(exc).__name__.lower()}",
            )
            raise
        finally:
            _ACTIVE_GATEWAY_IDENTITY.reset(token)
