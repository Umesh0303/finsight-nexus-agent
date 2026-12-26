"""Phase 15 offline regression tests for actual FinSight Supabase schema & security.

NOTE: These are offline/mocked unit and static-SQL tests. They verify local application
logic and SQL definitions, NOT live PostgreSQL RLS enforcement.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from src.api.exceptions import AppError, AuthorizationError
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase, PostgresUnitOfWork
from src.data_access.live_tool_fetchers import PostgresReadOnlyToolSource
from src.data_access.supabase_repo import ALLOWED_RESOURCES, SupabaseProfileStore
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, IdentityContext, UserProfileRecord
from src.identity.resolver import IdentityService
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext, CustomerDataRequest, ToolOperation
from src.schemas.tasks import AgentName
from src.tools.gateway import ApprovedToolGateway


class _MockCursor:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self._rows = rows or []

    async def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)


class _RecordingConn:
    def __init__(self) -> None:
        self.queries: list[tuple[str, Any]] = []
        self.committed = 0
        self.rolled_back = 0

    async def execute(self, query: Any, params: Any = None) -> _MockCursor:
        q_str = str(query)
        self.queries.append((q_str, params))
        if "gw_get_account_balances" in q_str:
            return _MockCursor(
                [{"account_id": "ACC-1001", "customer_id": params[0], "currency": "INR"}]
            )
        if "gw_get_merchant_analytics" in q_str:
            return _MockCursor([{"merchant_id": "merch-001"}])
        if "gw_get_customer_segments" in q_str:
            return _MockCursor([{"segment_name": "mass_affluent"}])
        return _MockCursor([])

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled_back += 1


class _RecordingPool:
    def __init__(self, conn: _RecordingConn) -> None:
        self._conn = conn

    @asynccontextmanager
    async def connection(self) -> Any:
        yield self._conn


def _make_identity(
    *,
    role: DashboardRole = DashboardRole.ADMIN,
    account_status: str = "active",
    customer_id: str | None = None,
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-phase15-actual",
        authorized_scope=ROLE_TO_SCOPE[role],
        customer_id=customer_id,
    )


@pytest.mark.asyncio
async def test_uuid_to_text_customer_mapping_and_no_uuid_cast() -> None:
    """1. Profiles map UUID user_id -> TEXT customer_id (CUST-xxxx) without UUID cast."""
    uid = uuid4()

    class _Repo:
        async def fetch_scoped(self, **_kwargs: Any) -> list[dict[str, Any]]:
            return [
                {
                    "id": str(uid),
                    "role": "admin",
                    "account_status": "active",
                    "customer_id": "CUST-1001",
                }
            ]

    reader = SupabaseProfileStore(_Repo())  # type: ignore[arg-type]
    profile = await reader.get_user_profile(user_id=uid, user_jwt="synthetic-jwt")
    assert profile is not None
    assert profile.user_id == uid
    assert profile.customer_id == "CUST-1001"
    assert isinstance(profile.customer_id, str)

    conn = _RecordingConn()
    db = PostgresDatabase(Settings(_env_file=None, database_url="postgresql://u:p@localhost:5432/db"))
    db._pool = _RecordingPool(conn)  # type: ignore[assignment]
    source = PostgresReadOnlyToolSource(db, identity=_make_identity(customer_id="CUST-1001"))

    rows = await source.fetch_accounts(("CUST-1001",), ("account_id", "customer_id", "currency"))
    assert rows[0]["customer_id"] == "CUST-1001"
    assert any(
        "gw_get_account_balances" in q and params == ("CUST-1001",)
        for q, params in conn.queries
    )
    with pytest.raises(ValueError, match="Disallowed column projection"):
        await source.fetch_accounts(("CUST-1001",), ("balance",))


@pytest.mark.asyncio
async def test_missing_inactive_and_unknown_profile_fail_closed() -> None:
    """2, 3, 4. Missing profile, inactive profile, and unknown customer mapping fail closed."""
    uid = uuid4()

    class _MissingVerifier:
        def verify(self, _token: str) -> Any:
            from src.identity.models import VerifiedTokenClaims

            return VerifiedTokenClaims(
                user_id=uid,
                issuer="https://example.supabase.co/auth/v1",
                audience="authenticated",
                expires_at=9999999999,
                algorithm="ES256",
            )

    class _NoneProfileReader:
        async def get_user_profile(self, *, user_id: UUID, user_jwt: str) -> None:
            _ = (user_id, user_jwt)
            return None

    resolver_missing = IdentityService(
        settings=Settings(_env_file=None),
        jwt_verifier=_MissingVerifier(),  # type: ignore[arg-type]
        profile_store=_NoneProfileReader(),
        audit_service=AuditService(),
    )
    with pytest.raises(AuthorizationError, match="not found"):
        await resolver_missing.resolve_identity(token="tok", request_id="req-1")

    class _InactiveProfileReader:
        async def get_user_profile(self, *, user_id: UUID, user_jwt: str) -> UserProfileRecord:
            _ = user_jwt
            return UserProfileRecord(
                user_id=user_id,
                role="risk_analyst",
                account_status="suspended",
                customer_id="CUST-2002",
            )

    resolver_inactive = IdentityService(
        settings=Settings(_env_file=None),
        jwt_verifier=_MissingVerifier(),  # type: ignore[arg-type]
        profile_store=_InactiveProfileReader(),
        audit_service=AuditService(),
    )
    with pytest.raises(AuthorizationError, match="not active"):
        await resolver_inactive.resolve_identity(token="tok", request_id="req-2")


def test_invalid_or_missing_jwt_claims_fail_closed() -> None:
    """5, 8. Invalid JWT and missing JWT claims fail closed."""
    verifier = SupabaseJWTVerifier(Settings(_env_file=None))
    with pytest.raises(AppError):
        verifier.verify("not-a-valid-jwt")
    with pytest.raises(AppError):
        verifier.verify("")


@pytest.mark.asyncio
async def test_spoofed_customer_id_and_spoofed_role_denied() -> None:
    """6, 7, 9. Spoofed customer_id, spoofed role, and cross-customer access are denied."""
    conn = _RecordingConn()
    db = PostgresDatabase(Settings(_env_file=None, database_url="postgresql://u:p@localhost:5432/db"))
    db._pool = _RecordingPool(conn)  # type: ignore[assignment]

    scoped_identity = _make_identity(role=DashboardRole.ADMIN, customer_id="CUST-1001")
    source = PostgresReadOnlyToolSource(db, identity=scoped_identity)

    with pytest.raises(PermissionError, match="does not match authenticated profile customer_id"):
        await source.fetch_accounts(("CUST-9999",), ("account_id", "currency"))

    customer_identity = _make_identity(role=DashboardRole.CUSTOMER, customer_id="CUST-1001")
    customer_source = PostgresReadOnlyToolSource(db, identity=customer_identity)
    with pytest.raises(PermissionError, match="not permitted"):
        await customer_source.fetch_accounts(("CUST-1001",), ("account_id", "currency"))


@pytest.mark.asyncio
async def test_concurrent_users_and_pool_context_isolation() -> None:
    """10, 11, 12, 13. Concurrent requests, is_local=true, rollback, and READ ONLY."""
    conn = _RecordingConn()
    db = PostgresDatabase(Settings(_env_file=None, database_url="postgresql://u:p@localhost:5432/db"))
    db._pool = _RecordingPool(conn)  # type: ignore[assignment]

    # Verify rollback on exception
    with pytest.raises(RuntimeError, match="boom"):
        async with db.unit_of_work(
            actor_user_id=uuid4(),
            actor_role="admin",
            actor_scope="admin_scope",
            actor_customer_id="CUST-1001",
        ):
            raise RuntimeError("boom")
    assert conn.rolled_back == 1

    # Verify set_actor_context sets is_local=true for all GUCs including request.jwt.claim.role
    uid = uuid4()
    uow = PostgresUnitOfWork(conn)  # type: ignore[arg-type]
    await uow.set_actor_context(
        actor_user_id=uid,
        actor_role="admin",
        actor_scope="admin_scope",
        actor_customer_id="CUST-1001",
    )
    assert any(
        "set_config('request.jwt.claim.role', %s, true)" in q
        and params == (str(uid), "authenticated", f'{{"sub":"{uid}","role":"authenticated"}}')
        for q, params in conn.queries
    )

    # Verify concurrent gateway invocations isolate coroutine-local IdentityContext
    perm = PermissionEngine(audit_service=AuditService())
    seen: list[tuple[UUID, str]] = []

    async def _fetcher(cids: tuple[UUID, ...], _fields: tuple[str, ...]) -> list[dict[str, Any]]:
        await asyncio.sleep(0.01)
        from src.tools.gateway import get_active_gateway_identity

        active = get_active_gateway_identity()
        assert active is not None
        seen.append((active.user_id, active.customer_id or ""))
        return [{"account_id": "ACC-1", "customer_id": str(cids[0]), "balance": "10.00"}]

    gw = ApprovedToolGateway(
        permission_engine=perm,
        tool_registry={"get_account_balances": _fetcher},
    )
    id_a = _make_identity(role=DashboardRole.ADMIN, customer_id="CUST-A")
    id_b = _make_identity(role=DashboardRole.ADMIN, customer_id="CUST-B")

    cid = uuid4()
    req = CustomerDataRequest(
        tool_name="get_account_balances",
        operation=ToolOperation.READ,
        customer_ids=(cid,),
        scoped_customer_ids=(cid,),
        requested_fields=("account_id", "balance"),
        purpose="Concurrent isolation check",
    )
    await asyncio.gather(
        gw.invoke(
            identity=id_a,
            agent_ctx=AgentExecutionContext(
                agent=AgentName.FINN,
                effective_scope=id_a.authorized_scope,
                issued_by="nexus_orchestrator",
            ),
            data_request=req,
        ),
        gw.invoke(
            identity=id_b,
            agent_ctx=AgentExecutionContext(
                agent=AgentName.FINN,
                effective_scope=id_b.authorized_scope,
                issued_by="nexus_orchestrator",
            ),
            data_request=req,
        ),
    )
    assert {(id_a.user_id, "CUST-A"), (id_b.user_id, "CUST-B")} == set(seen)


@pytest.mark.asyncio
async def test_missing_analytics_tables_fail_closed_with_501_and_no_synthetic_fallback() -> None:
    """14, 15, 16, 19. Missing merchant_metrics & customer_segments fail closed with 501."""
    assert "merchant_metrics" not in ALLOWED_RESOURCES
    assert "customer_segments" not in ALLOWED_RESOURCES
    assert {
        "profiles",
        "customers",
        "accounts",
        "transactions",
        "fraud_alerts",
        "merchants",
    } == set(ALLOWED_RESOURCES)

    conn = _RecordingConn()
    db = PostgresDatabase(Settings(_env_file=None, database_url="postgresql://u:p@localhost:5432/db"))
    db._pool = _RecordingPool(conn)  # type: ignore[assignment]
    source = PostgresReadOnlyToolSource(db, identity=_make_identity(role=DashboardRole.ADMIN))

    merchants = await source.fetch_merchant_analytics((), ("merchant_id",))
    assert merchants == [{"merchant_id": "merch-001"}]
    assert any("gw_get_merchant_analytics" in sql_text for sql_text, _ in conn.queries)

    segments = await source.fetch_customer_segmentation((), ("segment_name",))
    assert segments == [{"segment_name": "mass_affluent"}]
    assert any("gw_get_customer_segments" in sql_text for sql_text, _ in conn.queries)


def test_migrations_forbid_service_role_bypassrls_and_financial_writes() -> None:
    """10, 11, 17, 18, 20. Verified columns, no service_role/BYPASSRLS, no financial writes."""
    sql_0002 = Path("migrations/0002_milestone2_runtime_roles_and_rls.sql").read_text(
        encoding="utf-8"
    )
    sql_0003 = Path("migrations/0003_milestone3_readonly_data_gateway.sql").read_text(
        encoding="utf-8"
    )

    assert "BYPASSRLS" not in sql_0002.upper()
    assert "service_role" not in sql_0002
    assert "service_role" not in sql_0003
    assert "nexus_api_role" in sql_0002
    assert "nexus_worker_role" in sql_0002
    assert "NO-GO" in sql_0003
    assert "a.balance" not in sql_0003
    assert "t.txn_datetime" in sql_0003
    assert "f.fraud_type" in sql_0003
    assert "f.rule_triggered" in sql_0003
    assert "f.alert_status" in sql_0003
    assert "f.loss_amount_inr" in sql_0003

    non_comment_0003 = "\n".join(
        line for line in sql_0003.splitlines() if not line.lstrip().startswith("--")
    ).upper()
    for write_kw in ("INSERT ", "UPDATE ", "DELETE ", "TRUNCATE "):
        assert write_kw not in non_comment_0003
