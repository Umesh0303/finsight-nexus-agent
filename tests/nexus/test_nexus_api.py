"""End-to-end API tests for Phase 3 NEXUS task submission, polling, and result retrieval."""

import asyncio
import time
from uuid import UUID, uuid4

import jwt
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import UserProfileRecord
from src.identity.resolver import IdentityService
from src.main import create_app

TEST_SECRET = "test-only-hs256-signing-key-32-bytes-minimum"
TEST_ISSUER = "https://example.supabase.co/auth/v1"


def _mint(user_id: UUID) -> str:
    return jwt.encode(
        {
            "sub": str(user_id),
            "iss": TEST_ISSUER,
            "aud": "authenticated",
            "exp": int(time.time()) + 300,
        },
        TEST_SECRET,
        algorithm="HS256",
    )


async def test_authenticated_task_lifecycle_and_owner_isolation() -> None:
    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(TEST_SECRET),
        supabase_jwt_issuer=TEST_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    app = create_app(settings=settings)
    risk_user = uuid4()
    other_analyst = uuid4()
    customer_user = uuid4()

    class _Store:
        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            if user_id == risk_user:
                return UserProfileRecord(
                    user_id=user_id, role="risk_analyst", account_status="active"
                )
            if user_id == other_analyst:
                return UserProfileRecord(
                    user_id=user_id, role="business_analyst", account_status="active"
                )
            if user_id == customer_user:
                return UserProfileRecord(user_id=user_id, role="customer", account_status="active")
            return None

    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_Store(),
        audit_service=app.state.audit_service,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Unauthenticated rejected (401)
        r_unauth = await client.post("/api/v1/agent/tasks", json={"query": "Check fraud alerts"})
        assert r_unauth.status_code == 401

        # 2. Customer rejected (403)
        r_cust = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Check fraud alerts"},
            headers={"Authorization": f"Bearer {_mint(customer_user)}"},
        )
        assert r_cust.status_code == 403

        # 3. Risk analyst submits task (202) with idempotency_key
        headers = {"Authorization": f"Bearer {_mint(risk_user)}"}
        cust_id = str(uuid4())
        r_sub = await client.post(
            "/api/v1/agent/tasks",
            json={
                "query": "Investigate suspicious fraud velocity alerts",
                "customer_id": cust_id,
                "idempotency_key": "idem-key-001",
            },
            headers=headers,
        )
        assert r_sub.status_code == 202
        task_id = r_sub.json()["request_id"]

        # Duplicate idempotency_key returns same task_id
        r_dup = await client.post(
            "/api/v1/agent/tasks",
            json={
                "query": "Investigate suspicious fraud velocity alerts",
                "customer_id": cust_id,
                "idempotency_key": "idem-key-001",
            },
            headers=headers,
        )
        assert r_dup.status_code == 202
        assert r_dup.json()["request_id"] == task_id

        # Wait briefly for background LangGraph execution
        await asyncio.sleep(0.15)

        # 4. Poll status
        r_stat = await client.get(f"/api/v1/agent/tasks/{task_id}", headers=headers)
        assert r_stat.status_code == 200
        assert r_stat.json()["status"] == "completed"
        assert r_stat.json()["selected_agents"] == ["sherlock"]

        # 5. Retrieve validated result
        r_res = await client.get(f"/api/v1/agent/tasks/{task_id}/result", headers=headers)
        assert r_res.status_code == 200
        body = r_res.json()
        assert body["contains_mock_data"] is True
        assert body["selected_agents"] == ["sherlock"]
        assert len(body["findings"]) >= 1

        # 6. Another non-admin user cannot access this task (404)
        r_other = await client.get(
            f"/api/v1/agent/tasks/{task_id}",
            headers={"Authorization": f"Bearer {_mint(other_analyst)}"},
        )
        assert r_other.status_code == 404
