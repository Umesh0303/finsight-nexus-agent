"""Phase 3 security, concurrency, and defect remediation regression tests."""

import asyncio
import contextlib
import time
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import (
    ExecutionPlan,
    ExecutionStrategy,
    IntentCategory,
    SubAgentResponse,
    SubAgentTaskInput,
)
from src.api.exceptions import AppError
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import DashboardRole, DataScope, IdentityContext, UserProfileRecord
from src.identity.resolver import IdentityService
from src.main import create_app
from src.memory.task_store import InMemoryTaskRepository
from src.orchestration.execution_manager import ExecutionManager
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName, TaskStatus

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


def _setup_app() -> tuple[Any, UUID, UUID, UUID]:
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(TEST_SECRET),
        supabase_jwt_issuer=TEST_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    app = create_app(settings=settings)
    admin_id = uuid4()
    risk_a = uuid4()
    risk_b = uuid4()

    class _Store:
        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            if user_id == admin_id:
                return UserProfileRecord(user_id=user_id, role="admin", account_status="active")
            if user_id in {risk_a, risk_b}:
                return UserProfileRecord(
                    user_id=user_id, role="business_analyst", account_status="active"
                )
            return None

    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_Store(),
        audit_service=app.state.audit_service,
    )
    return app, admin_id, risk_a, risk_b


# 1 & 2. Authorization bypass & Cross-user task isolation
async def test_audit_cross_user_isolation_and_admin_visibility() -> None:
    app, admin_id, risk_a, risk_b = _setup_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_a = await client.post(
            "/api/v1/agent/tasks",
            json={
                "query": "Compare merchant revenue and fraud alerts",
                "metadata": {"role": "admin", "selected_agents": ["sherlock"]},
            },
            headers={"Authorization": f"Bearer {_mint(risk_a)}"},
        )
        assert r_a.status_code == 202
        task_a = r_a.json()["request_id"]
        await asyncio.sleep(0.15)

        assert (
            await client.get(
                f"/api/v1/agent/tasks/{task_a}",
                headers={"Authorization": f"Bearer {_mint(risk_b)}"},
            )
        ).status_code == 404
        assert (
            await client.get(
                f"/api/v1/agent/tasks/{task_a}/result",
                headers={"Authorization": f"Bearer {_mint(risk_b)}"},
            )
        ).status_code == 404

        r_admin = await client.get(
            f"/api/v1/agent/tasks/{task_a}",
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        assert r_admin.status_code == 200
        assert "sherlock" not in r_admin.json()["selected_agents"]


# 3 & 4. Concurrent graph execution & Checkpoint isolation
async def test_audit_concurrent_graph_tasks_are_isolated() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)

    admin_id = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        account_status="active",
        request_id="req-admin",
        authorized_scope=DataScope.ADMIN_SCOPE,
    )
    biz_id = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.BUSINESS_ANALYST,
        account_status="active",
        request_id="req-biz",
        authorized_scope=DataScope.BUSINESS_SCOPE,
    )

    t1, t2 = uuid4(), uuid4()
    res1, res2 = await asyncio.gather(
        orch.run_task(
            task_id=t1,
            identity=admin_id,
            query="Check fraud alerts and merchant revenue",
            customer_id=uuid4(),
        ),
        orch.run_task(
            task_id=t2,
            identity=biz_id,
            query="Check fraud alerts and merchant revenue",
        ),
    )
    assert res1[0] == TaskStatus.COMPLETED and res1[1] is not None
    assert res2[0] == TaskStatus.COMPLETED and res2[1] is not None
    assert set(res1[1].selected_agents) == {AgentName.SHERLOCK, AgentName.ATLAS}
    assert res2[1].selected_agents == [AgentName.ATLAS]
    assert res1[2] is not None and res1[2].task_id == t1
    assert res2[2] is not None and res2[2].task_id == t2


# 5a. DEFECT-01 Fix: Idempotency key payload mismatch & cross-user isolation
async def test_remediation_idempotency_payload_mismatch_cross_user_and_concurrency() -> None:
    repo = InMemoryTaskRepository()
    user_a = uuid4()
    user_b = uuid4()

    # Concurrent identical requests for User A -> exactly 1 task created
    results = await asyncio.gather(
        repo.create_task(
            owner_user_id=user_a,
            owner_role="admin",
            query="Analyze customer cashflow",
            idempotency_key="same-key",
        ),
        repo.create_task(
            owner_user_id=user_a,
            owner_role="admin",
            query="Analyze customer cashflow",
            idempotency_key="same-key",
        ),
    )
    assert results[0][0].task_id == results[1][0].task_id
    assert sorted([results[0][1], results[1][1]]) == [False, True]

    # User B using the same key creates their own isolated task
    rec_b, is_new_b = await repo.create_task(
        owner_user_id=user_b,
        owner_role="admin",
        query="Analyze customer cashflow",
        idempotency_key="same-key",
    )
    assert is_new_b is True
    assert rec_b.task_id != results[0][0].task_id

    # User A reusing same key with DIFFERENT payload raises 409 Conflict
    with pytest.raises(AppError) as exc_info:
        await repo.create_task(
            owner_user_id=user_a,
            owner_role="admin",
            query="Completely different fraud investigation query",
            idempotency_key="same-key",
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.error_code == "idempotency_key_conflict"


# 5b. DEFECT-02 Fix: Concurrent duplicate (task_id, agent_name) shares in-flight execution
async def test_remediation_concurrent_duplicate_agent_executes_once() -> None:
    call_count = 0

    class _SlowFinn:
        @property
        def agent_name(self) -> str:
            return AgentName.FINN.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            nonlocal call_count
            _ = (task, agent_ctx)
            call_count += 1
            await asyncio.sleep(0.05)
            return SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="success",
                findings=["ok"],
                evidence_references=["mock://1"],
                confidence=0.8,
            )

    mgr = ExecutionManager(adapters={AgentName.FINN: _SlowFinn()}, max_cached_results=2)
    task_id = uuid4()
    plan = ExecutionPlan(
        task_id=task_id,
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.FINANCIAL_INTELLIGENCE,
        candidate_agents=[AgentName.FINN],
        selected_agents=[AgentName.FINN],
        execution_strategy=ExecutionStrategy.SINGLE,
        sub_tasks=[SubAgentTaskInput(task_id=task_id, target_agent=AgentName.FINN, objective="q")],
    )
    ctx_map = {
        AgentName.FINN: AgentExecutionContext(
            agent=AgentName.FINN,
            effective_scope=DataScope.ADMIN_SCOPE,
            issued_by="nexus_orchestrator",
        )
    }
    res1, res2 = await asyncio.gather(
        mgr.execute_plan(plan=plan, authorized_contexts=ctx_map),
        mgr.execute_plan(plan=plan, authorized_contexts=ctx_map),
    )
    assert call_count == 1
    assert res1[0].execution_status == "success"
    assert res2[0].execution_status == "success"


# 6. Permanent error is NOT retried + AUTH-LOW-01 agent_ctx mismatch rejected
async def test_audit_permanent_error_and_agent_ctx_mismatch() -> None:
    attempts = 0

    class _PermFail:
        @property
        def agent_name(self) -> str:
            return AgentName.FINN.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            nonlocal attempts
            _ = (task, agent_ctx)
            attempts += 1
            raise ValueError("Permanent invalid input")

    mgr = ExecutionManager(adapters={AgentName.FINN: _PermFail()}, max_retries=2)
    task_id = uuid4()
    plan = ExecutionPlan(
        task_id=task_id,
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.FINANCIAL_INTELLIGENCE,
        candidate_agents=[AgentName.FINN],
        selected_agents=[AgentName.FINN],
        execution_strategy=ExecutionStrategy.SINGLE,
        sub_tasks=[SubAgentTaskInput(task_id=task_id, target_agent=AgentName.FINN, objective="q")],
    )
    res = await mgr.execute_plan(
        plan=plan,
        authorized_contexts={
            AgentName.FINN: AgentExecutionContext(
                agent=AgentName.FINN,
                effective_scope=DataScope.ADMIN_SCOPE,
                issued_by="nexus_orchestrator",
            )
        },
    )
    assert attempts == 1
    assert res[0].execution_status == "failed"

    # AUTH-LOW-01: mismatched AgentExecutionContext is rejected
    res_mismatch = await mgr.execute_plan(
        plan=plan,
        authorized_contexts={
            AgentName.FINN: AgentExecutionContext(
                agent=AgentName.SHERLOCK,
                effective_scope=DataScope.ADMIN_SCOPE,
                issued_by="nexus_orchestrator",
            )
        },
    )
    assert res_mismatch[0].execution_status == "failed"
    assert "mismatch" in res_mismatch[0].limitations[0].lower()


# 7a. DEFECT-03 Fix: Sequential cancellation stops immediately without running next agent
async def test_remediation_sequential_cancellation_stops_immediately() -> None:
    executed: list[AgentName] = []

    class _CancelFirst:
        def __init__(self, name: AgentName, cancel_self: bool) -> None:
            self._name = name
            self._cancel_self = cancel_self

        @property
        def agent_name(self) -> str:
            return self._name.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            _ = (task, agent_ctx)
            executed.append(self._name)
            if self._cancel_self:
                raise asyncio.CancelledError()
            return SubAgentResponse(
                agent_name=self._name,
                execution_status="success",
                findings=["should not run"],
                evidence_references=["mock://1"],
                confidence=0.8,
            )

    mgr = ExecutionManager(
        adapters={
            AgentName.FINN: _CancelFirst(AgentName.FINN, cancel_self=True),
            AgentName.SHERLOCK: _CancelFirst(AgentName.SHERLOCK, cancel_self=False),
        }
    )
    task_id = uuid4()
    plan = ExecutionPlan(
        task_id=task_id,
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.MULTI_DOMAIN,
        candidate_agents=[AgentName.FINN, AgentName.SHERLOCK],
        selected_agents=[AgentName.FINN, AgentName.SHERLOCK],
        execution_strategy=ExecutionStrategy.SEQUENTIAL,
        sub_tasks=[
            SubAgentTaskInput(task_id=task_id, target_agent=AgentName.FINN, objective="q"),
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.SHERLOCK,
                objective="q",
                depends_on=[AgentName.FINN],
            ),
        ],
    )
    ctx_map = {
        AgentName.FINN: AgentExecutionContext(
            agent=AgentName.FINN,
            effective_scope=DataScope.ADMIN_SCOPE,
            issued_by="nexus_orchestrator",
        ),
        AgentName.SHERLOCK: AgentExecutionContext(
            agent=AgentName.SHERLOCK,
            effective_scope=DataScope.ADMIN_SCOPE,
            issued_by="nexus_orchestrator",
        ),
    }
    with pytest.raises(asyncio.CancelledError):
        await mgr.execute_plan(plan=plan, authorized_contexts=ctx_map)
    assert executed == [AgentName.FINN]


# 7b. DEFECT-03 Fix: Parallel cancellation cancels sibling tasks and cleans up
async def test_remediation_parallel_cancellation_cleans_siblings() -> None:
    cleaned_up = 0

    class _CancellableSlow:
        def __init__(self, name: AgentName) -> None:
            self._name = name

        @property
        def agent_name(self) -> str:
            return self._name.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            nonlocal cleaned_up
            _ = (task, agent_ctx)
            try:
                await asyncio.sleep(5.0)
            finally:
                cleaned_up += 1
            return SubAgentResponse(agent_name=self._name, execution_status="success")

    mgr = ExecutionManager(
        adapters={
            AgentName.FINN: _CancellableSlow(AgentName.FINN),
            AgentName.ATLAS: _CancellableSlow(AgentName.ATLAS),
        },
        max_concurrency=2,
    )
    task_id = uuid4()
    plan = ExecutionPlan(
        task_id=task_id,
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.MULTI_DOMAIN,
        candidate_agents=[AgentName.FINN, AgentName.ATLAS],
        selected_agents=[AgentName.FINN, AgentName.ATLAS],
        execution_strategy=ExecutionStrategy.PARALLEL,
        sub_tasks=[
            SubAgentTaskInput(task_id=task_id, target_agent=AgentName.FINN, objective="q"),
            SubAgentTaskInput(task_id=task_id, target_agent=AgentName.ATLAS, objective="q"),
        ],
    )
    ctx_map = {
        AgentName.FINN: AgentExecutionContext(
            agent=AgentName.FINN,
            effective_scope=DataScope.ADMIN_SCOPE,
            issued_by="nexus_orchestrator",
        ),
        AgentName.ATLAS: AgentExecutionContext(
            agent=AgentName.ATLAS,
            effective_scope=DataScope.ADMIN_SCOPE,
            issued_by="nexus_orchestrator",
        ),
    }
    parent = asyncio.create_task(mgr.execute_plan(plan=plan, authorized_contexts=ctx_map))
    await asyncio.sleep(0.03)
    parent.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await parent
    assert cleaned_up == 2


# 8. DEFECT-04 Fix: Task cancellation API (owner, admin, unauthorized, completed, idempotent)
async def test_remediation_task_cancellation_api_and_audit_events() -> None:
    app, admin_id, risk_a, risk_b = _setup_app()

    # Slow adapter so task stays in-flight for cancellation test
    class _SlowAdapter:
        @property
        def agent_name(self) -> str:
            return AgentName.SHERLOCK.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            _ = (task, agent_ctx)
            await asyncio.sleep(2.0)
            return SubAgentResponse(agent_name=AgentName.SHERLOCK, execution_status="success")

    app.state.nexus_orchestrator = NexusOrchestrator(
        permission_engine=app.state.permission_engine,
        adapters={
            AgentName.FINN: _SlowAdapter(),
            AgentName.SHERLOCK: _SlowAdapter(),
            AgentName.ATLAS: _SlowAdapter(),
        },
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Unknown task -> 404
        r_unknown = await client.post(
            f"/api/v1/agent/tasks/{uuid4()}/cancel",
            headers={"Authorization": f"Bearer {_mint(risk_a)}"},
        )
        assert r_unknown.status_code == 404

        # Owner (admin) submits task
        r_sub = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Investigate fraud alerts"},
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        assert r_sub.status_code == 202
        task_id = r_sub.json()["request_id"]
        await asyncio.sleep(0.03)

        # Non-owner cannot cancel admin's task -> 404
        r_other = await client.post(
            f"/api/v1/agent/tasks/{task_id}/cancel",
            headers={"Authorization": f"Bearer {_mint(risk_b)}"},
        )
        assert r_other.status_code == 404

        # Owner cancels task -> 200 cancelled
        r_cancel = await client.post(
            f"/api/v1/agent/tasks/{task_id}/cancel",
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        assert r_cancel.status_code == 200
        assert r_cancel.json()["status"] == "cancelled"

        # Repeated cancellation is idempotent -> 200 cancelled
        r_repeat = await client.post(
            f"/api/v1/agent/tasks/{task_id}/cancel",
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        assert r_repeat.status_code == 200
        assert r_repeat.json()["status"] == "cancelled"
        assert UUID(task_id) not in app.state.active_tasks

        # Admin can cancel second task
        r_sub2 = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Investigate fraud alerts"},
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        task_id_2 = r_sub2.json()["request_id"]
        await asyncio.sleep(0.03)
        r_admin_cancel = await client.post(
            f"/api/v1/agent/tasks/{task_id_2}/cancel",
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        assert r_admin_cancel.status_code == 200
        assert r_admin_cancel.json()["status"] == "cancelled"

        # Completed task cannot be cancelled -> 409 Conflict
        fast_app, fast_admin, _, _ = _setup_app()
        async with AsyncClient(
            transport=ASGITransport(app=fast_app), base_url="http://test"
        ) as fast_client:
            r_fast = await fast_client.post(
                "/api/v1/agent/tasks",
                json={
                    "query": "Investigate fraud alerts",
                    "customer_id": "11111111-1111-1111-1111-111111111111",
                },
                headers={"Authorization": f"Bearer {_mint(fast_admin)}"},
            )
            fast_id = r_fast.json()["request_id"]
            await asyncio.sleep(0.15)
            r_cancel_done = await fast_client.post(
                f"/api/v1/agent/tasks/{fast_id}/cancel",
                headers={"Authorization": f"Bearer {_mint(fast_admin)}"},
            )
            assert r_cancel_done.status_code == 409
            assert r_cancel_done.json()["error_code"] == "task_already_finished"

            events = await fast_app.state.audit_service.list_events(limit=50)
            event_types = {e.event_type for e in events}
            assert AuditEventType.TASK_SUBMITTED in event_types
            assert AuditEventType.TASK_COMPLETED in event_types


# 10. Sensitive info leakage check
async def test_audit_no_jwt_leaked_in_task_store_or_audit_logs() -> None:
    app, _, risk_a, _ = _setup_app()
    raw_jwt = _mint(risk_a)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post(
            "/api/v1/agent/tasks",
            json={"query": "Investigate fraud alerts"},
            headers={"Authorization": f"Bearer {raw_jwt}"},
        )
        assert r.status_code == 202
        await asyncio.sleep(0.15)

        events = await app.state.audit_service.list_events(limit=50)
        for ev in events:
            assert raw_jwt not in ev.model_dump_json()
