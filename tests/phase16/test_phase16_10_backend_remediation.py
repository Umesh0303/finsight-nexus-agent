"""Phase 16.10 regression tests for backend authorization remediation."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase
from src.data_access.live_tool_fetchers import PostgresReadOnlyToolSource
from src.data_access.supabase_repo import SupabaseProfileStore
from src.identity.models import (
    ROLE_TO_SCOPE,
    DashboardRole,
    DataScope,
    IdentityContext,
    UserProfileRecord,
    VerifiedTokenClaims,
)
from src.identity.resolver import IdentityService
from src.permissions.controller import PermissionEngine
from src.permissions.policies import ROLE_AGENT_SCOPE_MATRIX
from src.schemas.tasks import AgentName


def _identity(
    role: DashboardRole,
    *,
    account_status: str = "active",
    customer_id: str | None = None,
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-p16-10",
        authorized_scope=ROLE_TO_SCOPE[role],
        customer_id=customer_id,
    )


@pytest.mark.asyncio
async def test_risk_analyst_denied_all_agents_and_live_db_tools() -> None:
    assert ROLE_AGENT_SCOPE_MATRIX[DashboardRole.RISK_ANALYST] == {
        AgentName.NEXUS: DataScope.RISK_SCOPE,
        AgentName.SHERLOCK: DataScope.RISK_SCOPE,
    }
    perm = PermissionEngine(audit_service=AuditService())
    risk = _identity(DashboardRole.RISK_ANALYST)
    for allowed_agent in (AgentName.NEXUS, AgentName.SHERLOCK):
        ctx = await perm.authorize_agent(identity=risk, agent=allowed_agent)
        assert ctx.effective_scope == DataScope.RISK_SCOPE
    for denied_agent in (AgentName.FINN, AgentName.ATLAS):
        with pytest.raises(AuthorizationError):
            await perm.authorize_agent(identity=risk, agent=denied_agent)

    db = PostgresDatabase(Settings(_env_file=None, database_url="postgresql://u:p@localhost:5432/db"))
    src = PostgresReadOnlyToolSource(db, identity=risk)
    with pytest.raises(PermissionError, match="not permitted"):
        await src.fetch_accounts(("CUST-A",), ("account_id",))
    with pytest.raises(PermissionError, match="not permitted"):
        await src.fetch_transactions(("CUST-A",), ("transaction_id",))
    with pytest.raises(PermissionError, match="not permitted"):
        await src.fetch_fraud_alerts(("CUST-A",), ("alert_id",))


@pytest.mark.asyncio
async def test_business_analyst_denied_raw_financial_tools_and_finn() -> None:
    assert AgentName.FINN not in ROLE_AGENT_SCOPE_MATRIX[DashboardRole.BUSINESS_ANALYST]
    assert AgentName.SHERLOCK not in ROLE_AGENT_SCOPE_MATRIX[DashboardRole.BUSINESS_ANALYST]
    assert AgentName.ATLAS in ROLE_AGENT_SCOPE_MATRIX[DashboardRole.BUSINESS_ANALYST]

    perm = PermissionEngine(audit_service=AuditService())
    biz = _identity(DashboardRole.BUSINESS_ANALYST)
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=biz, agent=AgentName.FINN)
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=biz, agent=AgentName.SHERLOCK)

    db = PostgresDatabase(Settings(_env_file=None, database_url="postgresql://u:p@localhost:5432/db"))
    src = PostgresReadOnlyToolSource(db, identity=biz)
    with pytest.raises(PermissionError, match="not permitted"):
        await src.fetch_accounts(("CUST-A",), ("account_id",))
    with pytest.raises(PermissionError, match="not permitted"):
        await src.fetch_transactions(("CUST-A",), ("transaction_id",))
    with pytest.raises(PermissionError, match="not permitted"):
        await src.fetch_fraud_alerts(("CUST-A",), ("alert_id",))


@pytest.mark.asyncio
async def test_identity_service_populates_customer_id_and_keeps_customer_disabled() -> None:
    uid = uuid4()

    class _Repo:
        async def fetch_scoped(self, **kwargs: Any) -> list[dict[str, Any]]:
            assert "customer_id" in kwargs["select_fields"]
            return [
                {
                    "id": str(uid),
                    "role": "admin",
                    "account_status": "active",
                    "customer_id": "CUST-42",
                }
            ]

    store = SupabaseProfileStore(_Repo())  # type: ignore[arg-type]

    class _Verifier:
        def verify(self, _tok: str) -> VerifiedTokenClaims:
            return VerifiedTokenClaims(
                user_id=uid,
                issuer="https://example.supabase.co/auth/v1",
                audience="authenticated",
                expires_at=9999999999,
                algorithm="ES256",
            )

    svc = IdentityService(
        settings=Settings(_env_file=None),
        jwt_verifier=_Verifier(),  # type: ignore[arg-type]
        profile_store=store,
        audit_service=AuditService(),
    )
    ident = await svc.resolve_identity(token="tok", request_id="req-cid")
    assert ident.customer_id == "CUST-42"

    # Customer self-service remains disabled (fail-closed)
    class _CustomerStore:
        async def get_user_profile(self, *, user_id: UUID, user_jwt: str) -> UserProfileRecord:
            _ = user_jwt
            return UserProfileRecord(
                user_id=user_id, role="customer", account_status="active", customer_id="CUST-99"
            )

    svc_cust = IdentityService(
        settings=Settings(_env_file=None),
        jwt_verifier=_Verifier(),  # type: ignore[arg-type]
        profile_store=_CustomerStore(),
        audit_service=AuditService(),
    )
    with pytest.raises(AuthorizationError, match="not authorized"):
        await svc_cust.resolve_identity(token="tok", request_id="req-cust-denied")


def test_migration_0003_is_admin_only_on_raw_financial_functions() -> None:
    sql_0003 = Path("migrations/0003_milestone3_readonly_data_gateway.sql").read_text(
        encoding="utf-8"
    )
    non_comment = "\n".join(
        line for line in sql_0003.splitlines() if not line.lstrip().startswith("--")
    )
    assert non_comment.count("agent_system.current_actor_role() = 'admin'") == 3
    assert "'risk_analyst'" not in non_comment
    assert "'business_analyst'" not in non_comment
