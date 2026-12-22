"""Phase 18.4.3.16 regression tests for shared tool invocation_id pairing."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from src.agents.atlas.agent import AtlasAgent
from src.agents.finn.agent import FinnAgent
from src.agents.nexus.schemas import SubAgentTaskInput
from src.agents.sherlock.agent import SherlockAgent
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import (
    AgentExecutionContext,
    CustomerDataRequest,
    ToolOperation,
)
from src.schemas.tasks import AgentName
from src.tools.gateway import ApprovedToolGateway, bind_active_task_id, reset_active_task_id


def _admin_identity() -> IdentityContext:
    return IdentityContext(
        request_id=str(uuid4()),
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        authorized_scope=ROLE_TO_SCOPE[DashboardRole.ADMIN],
        account_status="active",
    )


def _agent_ctx(agent: AgentName) -> AgentExecutionContext:
    return AgentExecutionContext(
        agent=agent,
        effective_scope=ROLE_TO_SCOPE[DashboardRole.ADMIN],
        issued_by="nexus_orchestrator",
    )


@pytest.mark.asyncio
async def test_successful_invocation_and_completion_share_invocation_id() -> None:
    """TOOL_INVOKED and its matching TOOL_COMPLETED must share one invocation_id."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    atlas = AtlasAgent(permission_engine=perm)
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        resp = await atlas.execute(
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.ATLAS,
                objective="Merchant analytics and customer segmentation",
                identity=_admin_identity(),
            ),
            _agent_ctx(AgentName.ATLAS),
        )
    finally:
        reset_active_task_id(token)

    assert resp.execution_status == "success"
    events = await audit.list_events(limit=50)
    tool_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_COMPLETED}
    ]
    assert len(tool_events) == 4

    by_tool: dict[str, list[Any]] = {}
    for ev in tool_events:
        assert ev.requesting_agent == "atlas"
        assert ev.requested_tool is not None
        by_tool.setdefault(ev.requested_tool, []).append(ev)

    assert set(by_tool.keys()) == {"get_merchant_analytics", "get_customer_segmentation"}
    invocation_ids: set[str] = set()
    for _tool_name, pair in by_tool.items():
        assert len(pair) == 2
        ids = {ev.metadata.get("invocation_id") for ev in pair}
        assert len(ids) == 1
        inv_id = next(iter(ids))
        assert isinstance(inv_id, str) and len(inv_id) > 0
        invocation_ids.add(inv_id)
    assert len(invocation_ids) == 2


@pytest.mark.asyncio
async def test_failed_invocation_and_cancellation_share_invocation_id() -> None:
    """TOOL_INVOKED and TOOL_FAILED must share invocation_id on errors and cancellations."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    identity = _admin_identity()

    async def _failing_fetcher(
        customer_ids: tuple[UUID, ...], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        _ = (customer_ids, fields)
        raise RuntimeError("simulated_tool_failure")

    async def _cancellable_fetcher(
        customer_ids: tuple[UUID, ...], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        _ = (customer_ids, fields)
        await asyncio.sleep(5)
        return []

    gateway = ApprovedToolGateway(
        permission_engine=perm,
        tool_registry={
            "get_account_balances": _failing_fetcher,
            "get_transaction_history": _cancellable_fetcher,
        },
    )
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        with pytest.raises(RuntimeError, match="simulated_tool_failure"):
            await gateway.invoke(
                identity=identity,
                agent_ctx=_agent_ctx(AgentName.FINN),
                data_request=CustomerDataRequest(
                    customer_ids=(uuid4(),),
                    tool_name="get_account_balances",
                    operation=ToolOperation.READ,
                    requested_fields=("balance",),
                    purpose="Verify failed tool invocation_id",
                ),
            )

        bg = asyncio.create_task(
            gateway.invoke(
                identity=identity,
                agent_ctx=_agent_ctx(AgentName.SHERLOCK),
                data_request=CustomerDataRequest(
                    customer_ids=(uuid4(),),
                    tool_name="get_transaction_history",
                    operation=ToolOperation.READ,
                    requested_fields=("amount",),
                    purpose="Verify cancelled tool invocation_id",
                ),
            )
        )
        await asyncio.sleep(0.02)
        bg.cancel()
        with pytest.raises(asyncio.CancelledError):
            await bg
    finally:
        reset_active_task_id(token)

    events = await audit.list_events(limit=50)
    finn_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.requesting_agent == "finn"
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_FAILED}
    ]
    assert len(finn_events) == 2
    assert len({e.metadata.get("invocation_id") for e in finn_events}) == 1
    assert not any(
        e.event_type == AuditEventType.TOOL_COMPLETED
        for e in events
        if e.metadata.get("task_id") == str(task_id)
    )

    sherlock_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.requesting_agent == "sherlock"
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_FAILED}
    ]
    assert len(sherlock_events) == 2
    assert len({e.metadata.get("invocation_id") for e in sherlock_events}) == 1
    assert {e.metadata.get("execution_status") for e in sherlock_events} == {"running", "cancelled"}


@pytest.mark.asyncio
async def test_concurrent_tool_executions_have_independent_invocation_ids() -> None:
    """Concurrent FINN, SHERLOCK, and ATLAS tool calls get independent paired invocation IDs."""
    audit = AuditService()
    perm = PermissionEngine(audit_service=audit)
    finn = FinnAgent(permission_engine=perm)
    sherlock = SherlockAgent(permission_engine=perm)
    atlas = AtlasAgent(permission_engine=perm)
    identity = _admin_identity()
    cust_id = uuid4()
    task_id = uuid4()
    token = bind_active_task_id(task_id)
    try:
        await asyncio.gather(
            finn.execute(
                SubAgentTaskInput(
                    task_id=task_id,
                    target_agent=AgentName.FINN,
                    objective="Balances",
                    customer_id=cust_id,
                    identity=identity,
                ),
                _agent_ctx(AgentName.FINN),
            ),
            sherlock.execute(
                SubAgentTaskInput(
                    task_id=task_id,
                    target_agent=AgentName.SHERLOCK,
                    objective="Fraud",
                    customer_id=cust_id,
                    identity=identity,
                ),
                _agent_ctx(AgentName.SHERLOCK),
            ),
            atlas.execute(
                SubAgentTaskInput(
                    task_id=task_id,
                    target_agent=AgentName.ATLAS,
                    objective="Merchants",
                    identity=identity,
                ),
                _agent_ctx(AgentName.ATLAS),
            ),
        )
    finally:
        reset_active_task_id(token)

    events = await audit.list_events(limit=100)
    tool_events = [
        e
        for e in events
        if e.metadata.get("task_id") == str(task_id)
        and e.event_type in {AuditEventType.TOOL_INVOKED, AuditEventType.TOOL_COMPLETED}
    ]
    assert len(tool_events) == 12  # 6 tools * 2 events each

    by_inv_id: dict[str, list[Any]] = {}
    for ev in tool_events:
        inv_id = ev.metadata.get("invocation_id")
        assert isinstance(inv_id, str)
        by_inv_id.setdefault(inv_id, []).append(ev)

    # 6 independent invocations, each with 1 TOOL_INVOKED + 1 TOOL_COMPLETED sharing agent & tool
    assert len(by_inv_id) == 6
    for pair in by_inv_id.values():
        assert len(pair) == 2
        assert {p.event_type for p in pair} == {
            AuditEventType.TOOL_INVOKED,
            AuditEventType.TOOL_COMPLETED,
        }
        assert len({p.requesting_agent for p in pair}) == 1
        assert len({p.requested_tool for p in pair}) == 1
