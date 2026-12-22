"""Phase 16.13 regression tests: immediate HTTP 403 for RISK_ANALYST on task API."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.api.dependencies import get_nexus_orchestrator
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import UserProfileRecord
from src.identity.resolver import IdentityService
from src.main import create_app
from src.schemas.tasks import AgentName, TaskStatus

_SECRET = "phase16-13-synthetic-hs256-secret-32chars"
_ISSUER = "https://example.supabase.co/auth/v1"


def _mint(user_id: UUID) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iss": _ISSUER,
            "aud": "authenticated",
            "exp": int((now + timedelta(minutes=10)).timestamp()),
            "iat": int(now.timestamp()),
        },
        _SECRET,
        algorithm="HS256",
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

    class _Store:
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
        profile_store=_Store(),
        audit_service=app.state.audit_service,
    )
    return app


@pytest.mark.asyncio
async def test_risk_analyst_rejected_immediately_without_creating_or_queuing_task() -> None:
    risk_id = uuid4()
    app = _setup_app({risk_id: "risk_analyst"})

    class _SpyOrchestrator:
        calls = 0

        async def run_task(self, **kwargs: object) -> object:
            _ = kwargs
            self.calls += 1
            raise AssertionError("Orchestrator must never be called for RISK_ANALYST")

    spy = _SpyOrchestrator()
    app.dependency_overrides[get_nexus_orchestrator] = lambda: spy

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Investigate fraud alerts"},
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert resp.status_code == 403
        assert resp.json()["error_code"] == "dashboard_role_not_permitted"

    assert spy.calls == 0
    assert app.state.task_repository._tasks == {}
    assert app.state.background_tasks == set()
    assert app.state.active_tasks == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("denied_role", "expected_error_code"),
    [
        ("risk_analyst", "dashboard_role_not_permitted"),
        ("customer", "role_customer_denied"),
        ("unassigned", "role_unassigned_denied"),
    ],
)
async def test_denied_roles_receive_403_on_task_submission(
    denied_role: str, expected_error_code: str
) -> None:
    uid = uuid4()
    app = _setup_app({uid: denied_role})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Analyze account activity"},
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert resp.status_code == 403
        assert resp.json()["error_code"] == expected_error_code


@pytest.mark.asyncio
async def test_admin_and_business_analyst_retain_approved_task_access() -> None:
    admin_id = uuid4()
    biz_id = uuid4()
    app = _setup_app({admin_id: "admin", biz_id: "business_analyst"})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_admin = await client.post(
            "/api/v1/agent/tasks",
            json={
                "query": "Analyze spending trends and fraud alerts",
                "customer_id": str(uuid4()),
            },
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        assert r_admin.status_code == 202
        admin_task_id = r_admin.json()["request_id"]

        r_biz = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Analyze spending trends, fraud alerts, and merchant performance"},
            headers={"Authorization": f"Bearer {_mint(biz_id)}"},
        )
        assert r_biz.status_code == 202
        biz_task_id = r_biz.json()["request_id"]

        await asyncio.sleep(0.2)

        admin_stat = await client.get(
            f"/api/v1/agent/tasks/{admin_task_id}",
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        assert admin_stat.status_code == 200
        assert admin_stat.json()["status"] == TaskStatus.COMPLETED.value

        biz_stat = await client.get(
            f"/api/v1/agent/tasks/{biz_task_id}",
            headers={"Authorization": f"Bearer {_mint(biz_id)}"},
        )
        assert biz_stat.status_code == 200
        assert biz_stat.json()["status"] == TaskStatus.COMPLETED.value
        assert AgentName.ATLAS.value in biz_stat.json()["selected_agents"]
        assert AgentName.FINN.value not in biz_stat.json()["selected_agents"]
        assert AgentName.SHERLOCK.value not in biz_stat.json()["selected_agents"]


@pytest.mark.asyncio
async def test_background_revalidation_rejects_downgrade_to_risk_analyst() -> None:
    uid = uuid4()
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(_SECRET),
        supabase_jwt_issuer=_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    app = create_app(settings=settings)
    revalidation_started = asyncio.Event()
    allow_revalidation = asyncio.Event()

    class _MutableStore:
        lookups = 0

        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            if user_id != uid:
                return None
            self.lookups += 1
            if self.lookups == 1:
                return UserProfileRecord(
                    user_id=uid, role="business_analyst", account_status="active"
                )
            revalidation_started.set()
            await allow_revalidation.wait()
            return UserProfileRecord(user_id=uid, role="risk_analyst", account_status="active")

    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_MutableStore(),
        audit_service=app.state.audit_service,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Analyze merchant performance"},
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert resp.status_code == 202
        task_id = resp.json()["request_id"]

        await asyncio.wait_for(revalidation_started.wait(), timeout=2.0)
        allow_revalidation.set()
        bg = list(app.state.background_tasks)
        if bg:
            await asyncio.gather(*bg, return_exceptions=True)

        # Downgraded user is now blocked at API boundary (403) and stored task is REJECTED.
        stat_resp = await client.get(
            f"/api/v1/agent/tasks/{task_id}",
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert stat_resp.status_code == 403
        stored = app.state.task_repository._tasks[UUID(task_id)]
        assert stored.status == TaskStatus.REJECTED
