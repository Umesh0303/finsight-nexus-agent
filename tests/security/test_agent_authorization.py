"""Tests for the Role x Agent permission matrix and FastAPI endpoint enforcement."""

import asyncio
import time
from uuid import UUID, uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import DashboardRole, DataScope, IdentityContext, UserProfileRecord
from src.identity.resolver import IdentityService
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName

TEST_SECRET = "test-only-hs256-signing-key-32-bytes-minimum"
TEST_ISSUER = "https://example.supabase.co/auth/v1"


def _identity(role: DashboardRole, scope: DataScope) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id="req-agent-matrix",
        authorized_scope=scope,
    )


@pytest.mark.parametrize(
    ("role", "scope", "agent", "expected_allowed", "expected_scope"),
    [
        # Admin: all 4
        (DashboardRole.ADMIN, DataScope.ADMIN_SCOPE, AgentName.NEXUS, True, DataScope.ADMIN_SCOPE),
        (DashboardRole.ADMIN, DataScope.ADMIN_SCOPE, AgentName.FINN, True, DataScope.ADMIN_SCOPE),
        (
            DashboardRole.ADMIN,
            DataScope.ADMIN_SCOPE,
            AgentName.SHERLOCK,
            True,
            DataScope.ADMIN_SCOPE,
        ),
        (DashboardRole.ADMIN, DataScope.ADMIN_SCOPE, AgentName.ATLAS, True, DataScope.ADMIN_SCOPE),
        # Risk Analyst: NEXUS, FINN (risk_scope), SHERLOCK; ATLAS denied
        (
            DashboardRole.RISK_ANALYST,
            DataScope.RISK_SCOPE,
            AgentName.NEXUS,
            True,
            DataScope.RISK_SCOPE,
        ),
        (
            DashboardRole.RISK_ANALYST,
            DataScope.RISK_SCOPE,
            AgentName.FINN,
            True,
            DataScope.RISK_SCOPE,
        ),
        (
            DashboardRole.RISK_ANALYST,
            DataScope.RISK_SCOPE,
            AgentName.SHERLOCK,
            True,
            DataScope.RISK_SCOPE,
        ),
        (DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE, AgentName.ATLAS, False, None),
        # Business Analyst: NEXUS, FINN (business_scope), ATLAS; SHERLOCK denied
        (
            DashboardRole.BUSINESS_ANALYST,
            DataScope.BUSINESS_SCOPE,
            AgentName.NEXUS,
            True,
            DataScope.BUSINESS_SCOPE,
        ),
        (
            DashboardRole.BUSINESS_ANALYST,
            DataScope.BUSINESS_SCOPE,
            AgentName.FINN,
            True,
            DataScope.BUSINESS_SCOPE,
        ),
        (
            DashboardRole.BUSINESS_ANALYST,
            DataScope.BUSINESS_SCOPE,
            AgentName.ATLAS,
            True,
            DataScope.BUSINESS_SCOPE,
        ),
        (DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE, AgentName.SHERLOCK, False, None),
        # Customer & Unassigned: all denied
        (DashboardRole.CUSTOMER, DataScope.NONE, AgentName.NEXUS, False, None),
        (DashboardRole.CUSTOMER, DataScope.NONE, AgentName.FINN, False, None),
        (DashboardRole.UNASSIGNED, DataScope.NONE, AgentName.NEXUS, False, None),
        (DashboardRole.UNASSIGNED, DataScope.NONE, AgentName.ATLAS, False, None),
    ],
)
async def test_role_agent_permission_matrix(
    role: DashboardRole,
    scope: DataScope,
    agent: AgentName,
    expected_allowed: bool,
    expected_scope: DataScope | None,
) -> None:
    engine = PermissionEngine(audit_service=AuditService())
    identity = _identity(role, scope)
    if expected_allowed:
        ctx = await engine.authorize_agent(identity=identity, agent=agent)
        assert ctx.agent == agent
        assert ctx.effective_scope == expected_scope
    else:
        with pytest.raises(AuthorizationError) as exc_info:
            await engine.authorize_agent(identity=identity, agent=agent)
        assert exc_info.value.error_code == "agent_not_permitted"


async def test_fastapi_endpoints_enforce_role_matrix() -> None:
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(TEST_SECRET),
        supabase_jwt_issuer=TEST_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    app = create_app(settings=settings)
    customer_id = uuid4()
    analyst_id = uuid4()

    class _MockStore:
        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            if user_id == customer_id:
                return UserProfileRecord(user_id=user_id, role="customer", account_status="active")
            if user_id == analyst_id:
                return UserProfileRecord(
                    user_id=user_id, role="business_analyst", account_status="active"
                )
            return None

    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_MockStore(),
        audit_service=app.state.audit_service,
    )

    def _tok(uid: UUID) -> str:
        return jwt.encode(
            {
                "sub": str(uid),
                "iss": TEST_ISSUER,
                "aud": "authenticated",
                "exp": int(time.time()) + 300,
            },
            TEST_SECRET,
            algorithm="HS256",
        )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Customer denied 403 on task submission & audit
        r_cust = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Show my account balance"},
            headers={"Authorization": f"Bearer {_tok(customer_id)}"},
        )
        assert r_cust.status_code == 403

        # Business Analyst denied 403 on /audit/logs (Admin & Risk Analyst only)
        r_audit = await client.get(
            "/api/v1/audit/logs",
            headers={"Authorization": f"Bearer {_tok(analyst_id)}"},
        )
        assert r_audit.status_code == 403

        # Business Analyst passes auth/role gate on /agent/tasks -> 202 Accepted in Phase 3
        r_task = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Summarize top merchant categories for Q3"},
            headers={"Authorization": f"Bearer {_tok(analyst_id)}"},
        )
        assert r_task.status_code == 202
        assert "request_id" in r_task.json()
        if app.state.background_tasks:
            await asyncio.gather(*list(app.state.background_tasks), return_exceptions=True)
