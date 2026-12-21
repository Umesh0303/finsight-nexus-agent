"""Phase 15 tests for Findings 1-4: JWT claims, actor context, concurrency, and rollback."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase
from src.data_access.live_tool_fetchers import PostgresReadOnlyToolSource
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest, ToolOperation
from src.schemas.tasks import AgentName
from src.tools.gateway import ApprovedToolGateway, get_active_gateway_identity


def _identity(
    *,
    role: DashboardRole = DashboardRole.RISK_ANALYST,
    scope: DataScope | None = None,
    status: str = "active",
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status=status,
        request_id=f"req-{uuid4()}",
        authorized_scope=scope if scope is not None else ROLE_TO_SCOPE[role],
    )


@pytest.mark.asyncio
async def test_missing_invalid_and_spoofed_actor_context_fails_closed() -> None:
    source_no_actor = PostgresReadOnlyToolSource(object())  # type: ignore[arg-type]
    with pytest.raises(PermissionError, match="Trusted actor IdentityContext"):
        await source_no_actor.fetch_accounts((uuid4(),), ("account_id",))

    for bad_identity in (
        _identity(role=DashboardRole.CUSTOMER),
        _identity(role=DashboardRole.UNASSIGNED),
        _identity(role=DashboardRole.RISK_ANALYST, status="suspended"),
        _identity(role=DashboardRole.RISK_ANALYST, scope=DataScope.BUSINESS_SCOPE),
    ):
        bad_source = PostgresReadOnlyToolSource(object(), identity=bad_identity)  # type: ignore[arg-type]
        with pytest.raises(PermissionError):
            await bad_source.fetch_accounts((uuid4(),), ("account_id",))


@pytest.mark.asyncio
async def test_concurrent_gateway_calls_isolate_actor_context_without_leakage() -> None:
    recorded_actors: list[tuple[UUID, str, str]] = []

    class _RecordingDB:
        schema = "agent_system"

        @asynccontextmanager
        async def unit_of_work(
            self,
            *,
            actor_user_id: UUID | None = None,
            actor_role: str | None = None,
            actor_scope: str | None = None,
            actor_customer_id: str | None = None,
            is_worker: bool = False,
        ) -> Any:
            _ = actor_customer_id
            assert actor_user_id is not None
            assert actor_role is not None
            assert actor_scope is not None
            recorded_actors.append((actor_user_id, actor_role, actor_scope))

            class _Conn:
                async def execute(self, query: Any, params: Any = None) -> Any:
                    await asyncio.sleep(0.01)

                    class _Cur:
                        async def fetchall(self) -> list[dict[str, Any]]:
                            return []

                    return _Cur()

            yield type("UOW", (), {"conn": _Conn()})()

    perm = PermissionEngine(audit_service=AuditService())
    source = PostgresReadOnlyToolSource(_RecordingDB())  # type: ignore[arg-type]
    gateway = ApprovedToolGateway(
        permission_engine=perm,
        tool_registry=source.as_finn_registry(),
    )

    user_a = _identity(role=DashboardRole.ADMIN)
    user_b = _identity(role=DashboardRole.ADMIN)
    cid_a = uuid4()
    cid_b = uuid4()

    async def _run_for(ident: IdentityContext, cid: UUID) -> None:
        ctx = AgentExecutionContext(
            agent=AgentName.FINN,
            effective_scope=ident.authorized_scope,
            issued_by="nexus_orchestrator",
        )
        await gateway.invoke(
            identity=ident,
            agent_ctx=ctx,
            data_request=CustomerDataRequest(
                tool_name="get_account_balances",
                operation=ToolOperation.ANALYZE,
                customer_ids=(cid,),
                requested_fields=("account_id", "currency"),
                purpose="Concurrent isolation test",
                scoped_customer_ids=(cid,),
            ),
        )

    await asyncio.gather(_run_for(user_a, cid_a), _run_for(user_b, cid_b))
    assert get_active_gateway_identity() is None
    assert set(recorded_actors) == {
        (user_a.user_id, "admin", "admin_scope"),
        (user_b.user_id, "admin", "admin_scope"),
    }


@pytest.mark.asyncio
async def test_unit_of_work_propagates_jwt_claims_and_resets_on_rollback() -> None:
    executed: list[tuple[str, Any]] = []
    rolled_back = 0

    class _FakeConn:
        async def execute(self, query: Any, params: Any = None) -> Any:
            executed.append((str(query), params))
            return None

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            nonlocal rolled_back
            rolled_back += 1

    class _FakePool:
        @asynccontextmanager
        async def connection(self) -> Any:
            yield _FakeConn()

    settings = Settings(
        _env_file=None,
        persistence_backend="postgres",
        database_url=SecretStr("postgresql://nexus_api:pass@127.0.0.1:5432/testdb"),
    )
    db = PostgresDatabase(settings, role="api")
    db._pool = _FakePool()  # type: ignore[assignment]
    uid = uuid4()

    with pytest.raises(RuntimeError, match="abort"):
        async with db.unit_of_work(
            actor_user_id=uid,
            actor_role="risk_analyst",
            actor_scope="risk_scope",
        ):
            raise RuntimeError("abort")

    assert rolled_back == 1
    assert any("request.jwt.claim.sub" in q and "request.jwt.claims" in q for q, _ in executed)
    assert any(
        params is not None
        and params == (str(uid), "authenticated", f'{{"sub":"{uid}","role":"authenticated"}}')
        for _, params in executed
    )


def test_rollback_script_drops_all_0001_0002_0003_objects_without_cascade() -> None:
    rb = Path("scripts/db/rollback_agent_system.sql").read_text(encoding="utf-8")
    non_comment_sql = "\n".join(
        line for line in rb.splitlines() if not line.lstrip().startswith("--")
    )
    assert "CASCADE" not in non_comment_sql.upper()
    assert "DROP SCHEMA IF EXISTS agent_system RESTRICT;" in rb

    rb_roles = Path("scripts/db/rollback_nexus_roles.sql").read_text(encoding="utf-8")
    expected_drops = (
        "gw_get_fraud_alerts(TEXT)",
        "gw_get_transaction_history(TEXT)",
        "gw_get_account_balances(TEXT)",
        "read_user_profile_status(UUID)",
        "current_actor_is_worker()",
        "current_actor_scope()",
        "current_actor_role()",
        "current_actor_user_id()",
        "verification_records",
        "action_executions",
        "approval_decisions",
        "approval_requests",
        "task_outbox",
        "task_execution_states",
        "action_proposals",
        "agent_tasks",
        "audit_logs",
        "prevent_audit_mutation()",
        "fencing_token_seq",
    )
    for obj in expected_drops:
        assert obj in rb
    for role in ("nexus_worker_role", "nexus_api_role"):
        assert role in rb_roles
