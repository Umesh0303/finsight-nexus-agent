"""Offline database approval audit tests covering all Phase 15 security checks."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.data_access.live_tool_fetchers import PostgresReadOnlyToolSource
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import CustomerDataRequest, ToolOperation
from src.schemas.tasks import AgentName, AgentTaskCreateRequest


def _identity(role: DashboardRole) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id=f"req-{uuid4()}",
        authorized_scope=ROLE_TO_SCOPE[role],
    )


@pytest.mark.asyncio
async def test_business_analyst_fraud_and_customer_pii_denied() -> None:
    perm = PermissionEngine(audit_service=AuditService())
    biz = _identity(DashboardRole.BUSINESS_ANALYST)

    # Business Analyst denied SHERLOCK
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=biz, agent=AgentName.SHERLOCK)

    # Business Analyst allowed ATLAS portfolio aggregates
    atlas_ctx = await perm.authorize_agent(identity=biz, agent=AgentName.ATLAS)
    decision = await perm.authorize_data_request(
        identity=biz,
        agent_ctx=atlas_ctx,
        data_request=CustomerDataRequest(
            tool_name="get_merchant_analytics",
            operation=ToolOperation.ANALYZE,
            customer_ids=(),
            requested_fields=("merchant_id", "merchant_name", "total_volume"),
            purpose="Portfolio merchant analytics",
        ),
    )
    assert decision.allowed is True

    # Business Analyst denied FINN (raw accounts/transactions)
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=biz, agent=AgentName.FINN)


@pytest.mark.asyncio
async def test_customer_isolation_and_unassigned_denied() -> None:
    perm = PermissionEngine(audit_service=AuditService())

    for denied_role in (DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED):
        ident = _identity(denied_role)
        for agent in AgentName:
            with pytest.raises(AuthorizationError):
                await perm.authorize_agent(identity=ident, agent=agent)

    # Risk Analyst denied FINN in Phase 16.10
    risk = _identity(DashboardRole.RISK_ANALYST)
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=risk, agent=AgentName.FINN)

    # Cross-customer access denied when target != scoped_customer_ids
    admin = _identity(DashboardRole.ADMIN)
    finn_ctx = await perm.authorize_agent(identity=admin, agent=AgentName.FINN)
    allowed_cid = uuid4()
    other_cid = uuid4()
    with pytest.raises(AuthorizationError):
        await perm.authorize_data_request(
            identity=admin,
            agent_ctx=finn_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_account_balances",
                operation=ToolOperation.ANALYZE,
                customer_ids=(other_cid,),
                requested_fields=("account_id", "currency"),
                purpose="Cross-customer access test",
                scoped_customer_ids=(allowed_cid,),
            ),
        )


def test_invalid_customer_id_and_spoofed_identity_rejected() -> None:
    with pytest.raises(ValueError, match="customer_id"):
        AgentTaskCreateRequest(query="Analyze customer", customer_id="CUST-;DROP TABLE")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        AgentTaskCreateRequest(query="Analyze customer", role="admin")  # type: ignore[call-arg]


def test_sql_migrations_public_revoke_read_only_and_append_only_verified() -> None:
    sql_0001 = Path("migrations/0001_milestone1_agent_system_core.sql").read_text(encoding="utf-8")
    sql_0002 = Path("migrations/0002_milestone2_runtime_roles_and_rls.sql").read_text(
        encoding="utf-8"
    )
    sql_0003 = Path("migrations/0003_milestone3_readonly_data_gateway.sql").read_text(
        encoding="utf-8"
    )

    # 0001: append-only audit trigger & PUBLIC revoke
    assert "trg_audit_logs_append_only" in sql_0001
    assert "REVOKE ALL ON SCHEMA agent_system FROM PUBLIC;" in sql_0001

    # 0002: NOBYPASSRLS / non-superuser roles & PUBLIC function revoke
    assert "NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT" in sql_0002
    assert (
        "REVOKE ALL ON FUNCTION agent_system.read_user_profile_status(UUID) FROM PUBLIC;"
        in sql_0002
    )

    # 0003: SECURITY INVOKER only, fixed search_path, PUBLIC revoke, TEXT customer_id
    assert "SECURITY INVOKER" in sql_0003
    assert "SECURITY DEFINER" not in sql_0003
    assert "SET search_path = ''" in sql_0003
    assert "REVOKE ALL ON FUNCTION agent_system.gw_get_fraud_alerts(TEXT) FROM PUBLIC;" in sql_0003


@pytest.mark.asyncio
async def test_live_tool_source_blocks_missing_or_disallowed_columns() -> None:
    source = PostgresReadOnlyToolSource(object(), identity=_identity(DashboardRole.ADMIN))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="At least one field"):
        await source.fetch_accounts((uuid4(),), ())
    with pytest.raises(ValueError, match="Disallowed column projection"):
        await source.fetch_accounts((uuid4(),), ("raw_sql_injection",))
