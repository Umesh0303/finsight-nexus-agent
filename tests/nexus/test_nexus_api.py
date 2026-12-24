"""End-to-end API tests for Phase 3 NEXUS task submission, polling, and result retrieval."""

import asyncio
import time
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
from src.schemas.tasks import TaskStatus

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
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(TEST_SECRET),
        supabase_jwt_issuer=TEST_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    app = create_app(settings=settings)
    biz_user = uuid4()
    other_biz = uuid4()
    risk_user = uuid4()
    customer_user = uuid4()

    class _Store:
        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            if user_id == biz_user:
                return UserProfileRecord(
                    user_id=user_id, role="business_analyst", account_status="active"
                )
            if user_id == other_biz:
                return UserProfileRecord(
                    user_id=user_id, role="business_analyst", account_status="active"
                )
            if user_id == risk_user:
                return UserProfileRecord(
                    user_id=user_id, role="risk_analyst", account_status="active"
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

        # 2. Customer and risk_analyst rejected immediately (403)
        r_cust = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Check fraud alerts"},
            headers={"Authorization": f"Bearer {_mint(customer_user)}"},
        )
        assert r_cust.status_code == 403

        r_risk = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Check fraud alerts"},
            headers={"Authorization": f"Bearer {_mint(risk_user)}"},
        )
        assert r_risk.status_code == 202

        # 3. Business analyst submits task (202) with idempotency_key
        headers = {"Authorization": f"Bearer {_mint(biz_user)}"}
        cust_id = str(uuid4())
        r_sub = await client.post(
            "/api/v1/agent/tasks",
            json={
                "query": "Analyze merchant performance trends",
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
                "query": "Analyze merchant performance trends",
                "customer_id": cust_id,
                "idempotency_key": "idem-key-001",
            },
            headers=headers,
        )
        assert r_dup.status_code == 202
        assert r_dup.json()["request_id"] == task_id

        # Wait briefly for background LangGraph execution
        await asyncio.sleep(0.15)

        # 4. Poll status (business_analyst -> ATLAS completes)
        r_stat = await client.get(f"/api/v1/agent/tasks/{task_id}", headers=headers)
        assert r_stat.status_code == 200
        assert r_stat.json()["status"] == TaskStatus.COMPLETED.value

        # 5. Result available for business_analyst
        r_res = await client.get(f"/api/v1/agent/tasks/{task_id}/result", headers=headers)
        assert r_res.status_code == 200

        # 6. Another non-admin user cannot access this task (404)
        r_other = await client.get(
            f"/api/v1/agent/tasks/{task_id}",
            headers={"Authorization": f"Bearer {_mint(other_biz)}"},
        )
        assert r_other.status_code == 404


@pytest.mark.parametrize(
    ("updated_role", "updated_status", "cancel_before_execution", "expected_status"),
    [
        ("admin", "active", False, TaskStatus.REJECTED),
        ("business_analyst", "suspended", False, TaskStatus.REJECTED),
        ("business_analyst", "active", True, TaskStatus.CANCELLED),
    ],
)
async def test_background_task_rejects_revoked_or_changed_identity(
    updated_role: str,
    updated_status: str,
    cancel_before_execution: bool,
    expected_status: TaskStatus,
) -> None:
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(TEST_SECRET),
        supabase_jwt_issuer=TEST_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    app = create_app(settings=settings)
    owner_id = uuid4()
    revalidation_started = asyncio.Event()
    allow_revalidation = asyncio.Event()

    class _MutableStore:
        profile = UserProfileRecord(
            user_id=owner_id,
            role="business_analyst",
            account_status="active",
        )
        lookups = 0

        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            self.lookups += 1
            if self.lookups == 2:
                revalidation_started.set()
                await allow_revalidation.wait()
            return self.profile if user_id == owner_id else None

    class _NoRunOrchestrator:
        calls = 0

        async def run_task(self, **kwargs: object) -> object:
            _ = kwargs
            self.calls += 1
            raise AssertionError("Orchestration must not start with stale identity.")

    store = _MutableStore()
    orchestrator = _NoRunOrchestrator()
    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=store,
        audit_service=app.state.audit_service,
    )
    app.dependency_overrides[get_nexus_orchestrator] = lambda: orchestrator

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.post(
                "/api/v1/agent/tasks",
                json={"query": "Investigate suspicious fraud alerts"},
                headers={"Authorization": f"Bearer {_mint(owner_id)}"},
            )
            assert response.status_code == 202
            task_id = UUID(response.json()["request_id"])
            await asyncio.wait_for(revalidation_started.wait(), timeout=2)

            if cancel_before_execution:
                await app.state.task_repository.update_task(
                    task_id,
                    actor_user_id=owner_id,
                    status=TaskStatus.CANCELLED,
                )
            else:
                store.profile = UserProfileRecord(
                    user_id=owner_id,
                    role=updated_role,
                    account_status=updated_status,
                )
            allow_revalidation.set()
            background = list(app.state.background_tasks)
            assert background
            await asyncio.wait_for(asyncio.gather(*background), timeout=2)

        record = await app.state.task_repository.get_task(
            task_id,
            actor_user_id=owner_id,
        )
        assert record is not None
        assert record.status == expected_status
        if expected_status == TaskStatus.REJECTED:
            assert record.error == "Task owner authorization could not be revalidated."
        assert orchestrator.calls == 0
    finally:
        allow_revalidation.set()


async def test_cross_instance_cancellation_cannot_be_overwritten_by_running_worker() -> None:
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(TEST_SECRET),
        supabase_jwt_issuer=TEST_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    app = create_app(settings=settings)
    owner_id = uuid4()
    orchestration_started = asyncio.Event()
    allow_orchestration_finish = asyncio.Event()

    class _StaticStore:
        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            if user_id != owner_id:
                return None
            return UserProfileRecord(
                user_id=owner_id,
                role="business_analyst",
                account_status="active",
            )

    class _BlockingOrchestrator:
        async def run_task(self, **kwargs: object) -> tuple[TaskStatus, object, object, str | None]:
            _ = kwargs
            orchestration_started.set()
            await allow_orchestration_finish.wait()
            return TaskStatus.COMPLETED, None, None, None

    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_StaticStore(),
        audit_service=app.state.audit_service,
    )
    app.dependency_overrides[get_nexus_orchestrator] = lambda: _BlockingOrchestrator()

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.post(
                "/api/v1/agent/tasks",
                json={"query": "Investigate synthetic suspicious activity"},
                headers={"Authorization": f"Bearer {_mint(owner_id)}"},
            )
            assert response.status_code == 202
            task_id = UUID(response.json()["request_id"])
            await asyncio.wait_for(orchestration_started.wait(), timeout=2)

            cancelled = await app.state.task_repository.update_task(
                task_id,
                actor_user_id=owner_id,
                status=TaskStatus.CANCELLED,
                error="Task was cancelled on another API instance.",
            )
            assert cancelled is not None

            allow_orchestration_finish.set()
            background = list(app.state.background_tasks)
            assert background
            await asyncio.wait_for(asyncio.gather(*background), timeout=2)

        record = await app.state.task_repository.get_task(
            task_id,
            actor_user_id=owner_id,
        )
        assert record is not None
        assert record.status == TaskStatus.CANCELLED
        assert record.error == "Task was cancelled on another API instance."
    finally:
        allow_orchestration_finish.set()
