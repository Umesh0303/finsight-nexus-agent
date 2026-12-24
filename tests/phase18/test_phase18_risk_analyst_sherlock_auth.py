from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase
from src.data_access.live_tool_fetchers import PostgresReadOnlyToolSource
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import (
    DashboardRole,
    DataScope,
    IdentityContext,
    UserProfileRecord,
)
from src.identity.resolver import IdentityService
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.permissions.models import CustomerDataRequest, ToolOperation
from src.schemas.tasks import AgentName, TaskStatus

_SECRET = "test-phase18-risk-analyst-sherlock-secret-32-bytes"
_ISSUER = "https://example.supabase.co/auth/v1"


def _mint(sub: UUID) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(sub),
            "iss": _ISSUER,
            "aud": "authenticated",
            "exp": int((now + timedelta(minutes=15)).timestamp()),
            "iat": int(now.timestamp()),
        },
        _SECRET,
        algorithm="HS256",
    )


def _identity(role: DashboardRole, scope: DataScope) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        authorized_scope=scope,
        account_status="active",
        request_id="req-phase18-risk-auth",
    )


def _setup_app(role_map: dict[UUID, str]) -> Any:
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(_SECRET),
        supabase_jwt_issuer=_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    app = create_app(settings=settings)

    class _ProfileStore:
        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            role = role_map.get(user_id)
            if role is None:
                return None
            return UserProfileRecord(user_id=user_id, role=role, account_status="active")

    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_ProfileStore(),
        audit_service=app.state.audit_service,
    )
    return app


@pytest.mark.asyncio
async def test_four_role_permission_matrix_for_all_agents() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    expected: dict[tuple[DashboardRole, DataScope], set[AgentName]] = {
        (DashboardRole.ADMIN, DataScope.ADMIN_SCOPE): {
            AgentName.NEXUS,
            AgentName.FINN,
            AgentName.SHERLOCK,
            AgentName.ATLAS,
        },
        (DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE): {
            AgentName.NEXUS,
            AgentName.ATLAS,
        },
        (DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE): {
            AgentName.NEXUS,
            AgentName.SHERLOCK,
        },
        (DashboardRole.CUSTOMER, DataScope.NONE): set(),
        (DashboardRole.UNASSIGNED, DataScope.NONE): set(),
    }
    for (role, scope), allowed_agents in expected.items():
        ident = _identity(role, scope)
        for agent in AgentName:
            if agent in allowed_agents:
                ctx = await engine.authorize_agent(identity=ident, agent=agent)
                assert ctx.effective_scope == scope
            else:
                with pytest.raises(AuthorizationError):
                    await engine.authorize_agent(identity=ident, agent=agent)


@pytest.mark.asyncio
@pytest.mark.parametrize("customer_id", ["CUST00018630", str(uuid4())])
async def test_risk_analyst_api_executes_sherlock_with_customer_scope(
    customer_id: str,
) -> None:
    risk_id = uuid4()
    app = _setup_app({risk_id: "risk_analyst"})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        submit = await client.post(
            "/api/v1/agent/tasks",
            json={
                "query": "Investigate suspicious fraud velocity and alerts",
                "customer_id": customer_id,
            },
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert submit.status_code == 202
        task_id = submit.json()["request_id"]

        await asyncio.sleep(0.25)

        status_resp = await client.get(
            f"/api/v1/agent/tasks/{task_id}",
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert status_resp.status_code == 200
        body = status_resp.json()
        assert body["status"] == TaskStatus.COMPLETED.value
        assert body["selected_agents"] == [AgentName.SHERLOCK.value]

        result_resp = await client.get(
            f"/api/v1/agent/tasks/{task_id}/result",
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert result_resp.status_code == 200
        result_body = result_resp.json()
        assert result_body["successful_agents"] == [AgentName.SHERLOCK.value]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "Analyze customer spending trends and account balances",
        "Compare merchant revenue and customer segments",
    ],
)
async def test_risk_analyst_denied_finn_and_atlas_workflows(query: str) -> None:
    orch = NexusOrchestrator(permission_engine=PermissionEngine(audit_service=AuditService()))
    status, plan, result, _ = await orch.run_task(
        task_id=uuid4(),
        identity=_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
        query=query,
        customer_id="CUST00018630",
    )
    assert status == TaskStatus.REJECTED
    assert plan is not None
    assert plan.selected_agents == []
    assert result is not None
    assert result.successful_agents == []


@pytest.mark.asyncio
async def test_risk_analyst_without_customer_id_skips_sherlock_safely() -> None:
    orch = NexusOrchestrator(permission_engine=PermissionEngine(audit_service=AuditService()))
    status, plan, result, _ = await orch.run_task(
        task_id=uuid4(),
        identity=_identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE),
        query="Investigate suspicious fraud velocity and alerts",
        customer_id=None,
    )
    assert plan is not None
    assert plan.selected_agents == [AgentName.SHERLOCK]
    assert result is not None
    assert result.successful_agents == []
    assert status == TaskStatus.BLOCKED


@pytest.mark.asyncio
async def test_risk_analyst_cross_customer_and_live_db_remain_denied() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    risk = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
    ctx = await engine.authorize_agent(identity=risk, agent=AgentName.SHERLOCK)

    with pytest.raises(AuthorizationError) as exc_info:
        await engine.authorize_data_request(
            identity=risk,
            agent_ctx=ctx,
            data_request=CustomerDataRequest(
                tool_name="get_fraud_alerts",
                operation=ToolOperation.INVESTIGATE,
                customer_ids=("CUST99999999",),
                requested_fields=("alert_id", "severity"),
                purpose="Cross-customer probe",
                scoped_customer_ids=("CUST00018630",),
            ),
        )
    assert exc_info.value.error_code == "cross_customer_access_denied"

    db = PostgresDatabase(
        Settings(_env_file=None, database_url="postgresql://u:p@localhost:5432/db")
    )
    live_source = PostgresReadOnlyToolSource(db, identity=risk)
    with pytest.raises(PermissionError, match="not permitted"):
        await live_source.fetch_fraud_alerts(("CUST00018630",), ("alert_id",))
