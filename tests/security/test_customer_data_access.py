"""Tests for customer data access permissions, field projection, and tool gateway."""

from typing import Any
from uuid import UUID, uuid4

import pytest
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest, ToolOperation
from src.schemas.tasks import AgentName
from src.tools.gateway import ApprovedToolGateway


def _make_identity(role: DashboardRole, scope: DataScope) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id="req-data-access",
        authorized_scope=scope,
    )


async def test_finn_permitted_data_and_business_scope_masking() -> None:
    audit = AuditService()
    engine = PermissionEngine(audit_service=audit)
    cust_id = uuid4()

    async def _fake_profile_fetcher(
        customer_ids: tuple[UUID, ...], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        _ = fields
        return [
            {
                "customer_id": str(customer_ids[0]),
                "segment": "mass_affluent",
                "risk_tier": "low",
                "created_at": "2026-01-01T00:00:00Z",
            }
        ]

    gateway = ApprovedToolGateway(
        permission_engine=engine,
        tool_registry={"get_customer_financial_profile": _fake_profile_fetcher},
    )

    biz = _make_identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
    with pytest.raises(AuthorizationError):
        await engine.authorize_agent(identity=biz, agent=AgentName.FINN)

    admin = _make_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    agent_ctx = await engine.authorize_agent(identity=admin, agent=AgentName.FINN)
    rows = await gateway.invoke(
        identity=admin,
        agent_ctx=agent_ctx,
        data_request=CustomerDataRequest(
            tool_name="get_customer_financial_profile",
            operation=ToolOperation.ANALYZE,
            customer_ids=(cust_id,),
            requested_fields=("customer_id", "segment"),
            purpose="Admin profile summary",
            scoped_customer_ids=(cust_id,),
        ),
    )
    assert len(rows) == 1
    assert rows[0]["segment"] == "mass_affluent"
    assert rows[0]["customer_id"] == str(cust_id)


async def test_sherlock_permitted_investigation_data() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    cust_id = uuid4()
    risk = _make_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
    risk_ctx = await engine.authorize_agent(identity=risk, agent=AgentName.SHERLOCK)
    risk_decision = await engine.authorize_data_request(
        identity=risk,
        agent_ctx=risk_ctx,
        data_request=CustomerDataRequest(
            tool_name="get_fraud_alerts",
            operation=ToolOperation.INVESTIGATE,
            customer_ids=(cust_id,),
            requested_fields=("alert_id", "customer_id", "severity", "indicator_type"),
            purpose="Investigate velocity alert",
            scoped_customer_ids=(cust_id,),
        ),
    )
    assert risk_decision.allowed is True

    identity = _make_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    agent_ctx = await engine.authorize_agent(identity=identity, agent=AgentName.SHERLOCK)

    decision = await engine.authorize_data_request(
        identity=identity,
        agent_ctx=agent_ctx,
        data_request=CustomerDataRequest(
            tool_name="get_fraud_alerts",
            operation=ToolOperation.INVESTIGATE,
            customer_ids=(cust_id,),
            requested_fields=("alert_id", "customer_id", "severity", "indicator_type"),
            purpose="Investigate velocity alert",
            scoped_customer_ids=(cust_id,),
        ),
    )
    assert decision.allowed is True


async def test_atlas_permitted_aggregate_analytics() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    identity = _make_identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
    agent_ctx = await engine.authorize_agent(identity=identity, agent=AgentName.ATLAS)

    decision = await engine.authorize_data_request(
        identity=identity,
        agent_ctx=agent_ctx,
        data_request=CustomerDataRequest(
            tool_name="get_merchant_analytics",
            operation=ToolOperation.AGGREGATE,
            customer_ids=(),
            requested_fields=("merchant_id", "merchant_name", "total_volume"),
            purpose="Top merchants report",
        ),
    )
    assert decision.allowed is True


async def test_cross_customer_access_is_denied() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    allowed_customer = uuid4()
    other_customer = uuid4()
    identity = _make_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    agent_ctx = await engine.authorize_agent(identity=identity, agent=AgentName.SHERLOCK)

    with pytest.raises(AuthorizationError) as exc_info:
        await engine.authorize_data_request(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_fraud_alerts",
                operation=ToolOperation.INVESTIGATE,
                customer_ids=(other_customer,),
                requested_fields=("alert_id", "severity"),
                purpose="Unauthorized customer lookup",
                scoped_customer_ids=(allowed_customer,),
            ),
        )
    assert exc_info.value.error_code == "cross_customer_access_denied"


async def test_non_admin_customer_access_requires_resolved_server_scope() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    for role, scope in (
        (DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE),
        (DashboardRole.CUSTOMER, DataScope.NONE),
        (DashboardRole.UNASSIGNED, DataScope.NONE),
    ):
        with pytest.raises(AuthorizationError):
            await engine.authorize_agent(
                identity=_make_identity(role, scope),
                agent=AgentName.SHERLOCK,
            )

    risk = _make_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
    risk_ctx = await engine.authorize_agent(identity=risk, agent=AgentName.SHERLOCK)
    with pytest.raises(AuthorizationError) as exc_info:
        await engine.authorize_data_request(
            identity=risk,
            agent_ctx=risk_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_fraud_alerts",
                operation=ToolOperation.INVESTIGATE,
                customer_ids=(uuid4(),),
                requested_fields=("alert_id", "severity"),
                purpose="Unresolved scope check",
                scoped_customer_ids=None,
            ),
        )
    assert exc_info.value.error_code == "customer_scope_not_resolved"


async def test_unauthorized_field_request_is_denied() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    identity = _make_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    agent_ctx = await engine.authorize_agent(identity=identity, agent=AgentName.FINN)
    customer_id = uuid4()

    with pytest.raises(AuthorizationError) as exc_info:
        await engine.authorize_data_request(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_customer_financial_profile",
                operation=ToolOperation.READ,
                customer_ids=(customer_id,),
                requested_fields=("customer_id", "raw_ssn_secret"),
                purpose="Attempt to read restricted field",
                scoped_customer_ids=(customer_id,),
            ),
        )
    assert exc_info.value.error_code == "unauthorized_fields_requested"


async def test_missing_customer_scope_is_denied() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    identity = _make_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    agent_ctx = await engine.authorize_agent(identity=identity, agent=AgentName.FINN)

    with pytest.raises(AuthorizationError) as exc_info:
        await engine.authorize_data_request(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_account_balances",
                operation=ToolOperation.READ,
                customer_ids=(),
                requested_fields=("balance",),
                purpose="Unscoped balance dump attempt",
            ),
        )
    assert exc_info.value.error_code == "missing_customer_scope"


async def test_spoofed_agent_context_cannot_bypass_permissions() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    identity = _make_identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
    # Spoofed AgentExecutionContext claiming SHERLOCK + ADMIN_SCOPE
    spoofed_ctx = AgentExecutionContext(
        agent=AgentName.SHERLOCK,
        effective_scope=DataScope.ADMIN_SCOPE,
        issued_by="nexus_orchestrator",
    )

    with pytest.raises(AuthorizationError) as exc_info:
        await engine.authorize_data_request(
            identity=identity,
            agent_ctx=spoofed_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_fraud_alerts",
                operation=ToolOperation.INVESTIGATE,
                customer_ids=(uuid4(),),
                requested_fields=("alert_id",),
                purpose="Bypass attempt",
            ),
        )
    assert exc_info.value.error_code == "agent_context_mismatch"


async def test_invalid_or_disallowed_tool_request_is_denied() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    identity = _make_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    agent_ctx = await engine.authorize_agent(identity=identity, agent=AgentName.FINN)

    with pytest.raises(AuthorizationError) as exc_info:
        await engine.authorize_data_request(
            identity=identity,
            agent_ctx=agent_ctx,
            data_request=CustomerDataRequest(
                tool_name="execute_arbitrary_sql",
                operation=ToolOperation.READ,
                customer_ids=(uuid4(),),
                requested_fields=("id",),
                purpose="Arbitrary SQL attempt",
            ),
        )
    assert exc_info.value.error_code == "tool_not_permitted_for_agent"
