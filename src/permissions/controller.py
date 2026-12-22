"""Centralized 10-step fail-closed Permission & Identity Control Layer."""

from collections.abc import Awaitable, Callable
from typing import Any, Literal, NoReturn
from uuid import UUID

from src.api.exceptions import AuthorizationError
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.permissions.models import (
    AgentExecutionContext,
    CustomerDataRequest,
    PermissionDecision,
)
from src.permissions.policies import (
    DEFAULT_TOOL_POLICIES,
    ROLE_AGENT_SCOPE_MATRIX,
    ToolPolicy,
)
from src.schemas.tasks import AgentName


def _mask_value(value: Any) -> str:
    text = str(value)
    if len(text) <= 4:
        return "****"
    return f"****{text[-4:]}"


def project_and_mask_records(
    records: list[dict[str, Any]],
    *,
    permitted_fields: tuple[str, ...],
    masked_fields: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Apply strict field-level projection and masking before returning data to agents."""
    masked_set = set(masked_fields)
    projected: list[dict[str, Any]] = []
    for row in records:
        filtered_row: dict[str, Any] = {}
        for field in permitted_fields:
            if field in row:
                filtered_row[field] = _mask_value(row[field]) if field in masked_set else row[field]
        projected.append(filtered_row)
    return projected


class PermissionEngine:
    """Mandatory fail-closed authorization gateway for all agent & data requests."""

    def __init__(
        self,
        *,
        audit_service: AuditService,
        tool_policies: dict[str, ToolPolicy] | None = None,
    ) -> None:
        self._audit = audit_service
        self._tool_policies = tool_policies if tool_policies is not None else DEFAULT_TOOL_POLICIES

    async def authorize_agent(
        self,
        *,
        identity: IdentityContext,
        agent: AgentName,
        issued_by: Literal["api_gateway", "nexus_orchestrator"] = "api_gateway",
    ) -> AgentExecutionContext:
        """Steps 1-4: Verify canonical role is authorized to invoke the target agent."""
        allowed_agents = ROLE_AGENT_SCOPE_MATRIX.get(identity.role, {})
        effective_scope = allowed_agents.get(agent)

        if effective_scope is None or effective_scope == DataScope.NONE:
            await self._audit.record(
                request_id=identity.request_id,
                event_type=AuditEventType.AGENT_INVOCATION_DENIED,
                access_decision="DENY",
                reason_code="agent_not_permitted_for_role",
                user_id=identity.user_id,
                canonical_role=identity.role.value,
                requesting_agent=agent.value,
            )
            raise AuthorizationError(
                f"Role '{identity.role.value}' is not authorized to invoke '{agent.value}'.",
                error_code="agent_not_permitted",
            )

        await self._audit.record(
            request_id=identity.request_id,
            event_type=AuditEventType.AGENT_INVOCATION_ALLOWED,
            access_decision="ALLOW",
            reason_code="agent_permitted",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            requesting_agent=agent.value,
            metadata={"effective_scope": effective_scope.value, "issued_by": issued_by},
        )
        return AgentExecutionContext(
            agent=agent,
            effective_scope=effective_scope,
            issued_by=issued_by,
        )

    async def authorize_data_request(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        data_request: CustomerDataRequest,
    ) -> PermissionDecision:
        """Steps 4-10: Validate agent, tool, operation, customer scope, and fields."""
        customer_ref = (
            str(data_request.customer_ids[0])
            if len(data_request.customer_ids) == 1
            else f"batch:{len(data_request.customer_ids)}"
        )

        await self._audit.record(
            request_id=identity.request_id,
            event_type=AuditEventType.DATA_ACCESS_REQUESTED,
            access_decision="INFO",
            reason_code="evaluating_data_request",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            requesting_agent=agent_ctx.agent.value,
            requested_tool=data_request.tool_name,
            customer_ref=customer_ref,
            metadata={
                "operation": data_request.operation.value,
                "field_count": len(data_request.requested_fields),
            },
        )

        # Verify agent is still permitted for this role (defense-in-depth)
        role_scope = ROLE_AGENT_SCOPE_MATRIX.get(identity.role, {}).get(agent_ctx.agent)
        if role_scope is None or role_scope != agent_ctx.effective_scope:
            await self._deny(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                customer_ref=customer_ref,
                event_type=AuditEventType.PERMISSION_VIOLATION,
                reason_code="agent_context_mismatch",
            )

        # Step 5: Verify tool exists and agent is allowed to use it
        policy = self._tool_policies.get(data_request.tool_name)
        if policy is None or agent_ctx.agent not in policy.allowed_agents:
            await self._deny(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                customer_ref=customer_ref,
                event_type=AuditEventType.TOOL_AUTHORIZATION_DENIED,
                reason_code="tool_not_permitted_for_agent",
            )

        # Step 6: Verify operation is allowed
        if data_request.operation not in policy.allowed_operations:
            await self._deny(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                customer_ref=customer_ref,
                event_type=AuditEventType.TOOL_AUTHORIZATION_DENIED,
                reason_code="operation_not_permitted",
            )

        # Step 7: Validate customer IDs and permitted customer scope
        if policy.requires_customer_id and not data_request.customer_ids:
            await self._deny(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                customer_ref=customer_ref,
                event_type=AuditEventType.INVALID_CUSTOMER_SCOPE,
                reason_code="missing_customer_scope",
            )

        if len(data_request.customer_ids) > policy.max_customer_ids:
            await self._deny(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                customer_ref=customer_ref,
                event_type=AuditEventType.INVALID_CUSTOMER_SCOPE,
                reason_code="customer_batch_limit_exceeded",
            )

        if (
            data_request.customer_ids
            and data_request.scoped_customer_ids is None
            and identity.role != DashboardRole.ADMIN
        ):
            await self._deny(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                customer_ref=customer_ref,
                event_type=AuditEventType.INVALID_CUSTOMER_SCOPE,
                reason_code="customer_scope_not_resolved",
            )

        if data_request.scoped_customer_ids is not None:
            allowed_set = {str(cid) for cid in data_request.scoped_customer_ids}
            if any(str(cid) not in allowed_set for cid in data_request.customer_ids):
                await self._deny(
                    identity=identity,
                    agent_ctx=agent_ctx,
                    data_request=data_request,
                    customer_ref=customer_ref,
                    event_type=AuditEventType.INVALID_CUSTOMER_SCOPE,
                    reason_code="cross_customer_access_denied",
                )

        # Step 8: Validate requested fields against scope field policy
        field_policy = policy.field_policies.get(agent_ctx.effective_scope)
        if field_policy is None:
            await self._deny(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                customer_ref=customer_ref,
                event_type=AuditEventType.DATA_ACCESS_DENIED,
                reason_code="scope_not_permitted_for_tool",
            )

        disallowed_fields = [
            f for f in data_request.requested_fields if f not in field_policy.allowed_fields
        ]
        if disallowed_fields:
            await self._deny(
                identity=identity,
                agent_ctx=agent_ctx,
                data_request=data_request,
                customer_ref=customer_ref,
                event_type=AuditEventType.INVALID_FIELD_REQUEST,
                reason_code="unauthorized_fields_requested",
                extra_metadata={"disallowed_field_count": len(disallowed_fields)},
            )

        masked = tuple(f for f in data_request.requested_fields if f in field_policy.masked_fields)
        await self._audit.record(
            request_id=identity.request_id,
            event_type=AuditEventType.DATA_ACCESS_APPROVED,
            access_decision="ALLOW",
            reason_code="data_access_authorized",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            requesting_agent=agent_ctx.agent.value,
            requested_tool=data_request.tool_name,
            customer_ref=customer_ref,
            metadata={"permitted_field_count": len(data_request.requested_fields)},
        )
        return PermissionDecision(
            allowed=True,
            reason_code="data_access_authorized",
            effective_scope=agent_ctx.effective_scope,
            permitted_fields=data_request.requested_fields,
            masked_fields=masked,
        )

    async def execute_authorized(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        data_request: CustomerDataRequest,
        fetcher: Callable[
            [tuple[str | UUID, ...], tuple[str, ...]], Awaitable[list[dict[str, Any]]]
        ],
    ) -> list[dict[str, Any]]:
        """Authorize a data request, fetch via approved tool, and project/mask fields."""
        decision = await self.authorize_data_request(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=data_request,
        )
        raw_rows = await fetcher(data_request.customer_ids, decision.permitted_fields)
        return project_and_mask_records(
            raw_rows,
            permitted_fields=decision.permitted_fields,
            masked_fields=decision.masked_fields,
        )

    async def _deny(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        data_request: CustomerDataRequest,
        customer_ref: str,
        event_type: AuditEventType,
        reason_code: str,
        extra_metadata: dict[str, Any] | None = None,
    ) -> NoReturn:
        await self._audit.record(
            request_id=identity.request_id,
            event_type=event_type,
            access_decision="DENY",
            reason_code=reason_code,
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            requesting_agent=agent_ctx.agent.value,
            requested_tool=data_request.tool_name,
            customer_ref=customer_ref,
            metadata=extra_metadata or {},
        )
        raise AuthorizationError(
            "Requested data access is not authorized.",
            error_code=reason_code,
        )
