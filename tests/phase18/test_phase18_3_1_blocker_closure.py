"""Phase 18.3.1 security blocker closure tests (offline + disposable PG 18.6)."""

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import psycopg
import pytest
from src.data_access.db import PostgresUnitOfWork
from src.data_access.live_tool_fetchers import _validate_actor_identity
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, IdentityContext

PG_BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_LOCAL_PG = os.environ.get("NEXUS_RUN_LOCAL_PG_TESTS") == "1"


@pytest.mark.asyncio
async def test_set_actor_context_rejects_invalid_role() -> None:
    """PostgresUnitOfWork.set_actor_context must fail closed on unknown roles."""
    uow = PostgresUnitOfWork(AsyncMock())
    with pytest.raises(ValueError, match="Unsupported actor_role"):
        await uow.set_actor_context(
            actor_user_id=uuid.uuid4(),
            actor_role="superadmin",
            actor_scope="all",
        )


def test_live_tool_fetcher_rejects_missing_inactive_and_restricted_actors() -> None:
    """_validate_actor_identity must reject None, inactive, and restricted roles."""
    with pytest.raises(PermissionError, match="Trusted actor IdentityContext"):
        _validate_actor_identity(None)

    inactive = IdentityContext(
        request_id=str(uuid.uuid4()),
        user_id=uuid.uuid4(),
        role=DashboardRole.ADMIN,
        authorized_scope=ROLE_TO_SCOPE[DashboardRole.ADMIN],
        account_status="suspended",
    )
    with pytest.raises(PermissionError, match="not active"):
        _validate_actor_identity(inactive)

    for role in (
        DashboardRole.CUSTOMER,
        DashboardRole.RISK_ANALYST,
        DashboardRole.BUSINESS_ANALYST,
        DashboardRole.UNASSIGNED,
    ):
        ctx = IdentityContext(
            request_id=str(uuid.uuid4()),
            user_id=uuid.uuid4(),
            role=role,
            authorized_scope=ROLE_TO_SCOPE[role],
            account_status="active",
        )
        with pytest.raises(PermissionError):
            _validate_actor_identity(ctx)


def test_0005_defines_atlas_budget_and_audit_tables() -> None:
    """Verify 0005 enforces atomic hourly query budgets and non-PII query audit."""
    sql_0005 = (REPO_ROOT / "migrations/0005_phase18_2_atlas_and_public_rls.sql").read_text(
        encoding="utf-8"
    )
    assert "agent_system.atlas_query_budgets" in sql_0005
    assert "agent_system.atlas_query_audit" in sql_0005
    assert "ALTER TABLE agent_system.atlas_query_budgets FORCE ROW LEVEL SECURITY;" in sql_0005
    assert "ALTER TABLE agent_system.atlas_query_audit FORCE ROW LEVEL SECURITY;" in sql_0005
    assert "v_query_count > 30" in sql_0005


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run_pg_cmd(exe: str, args: list[str]) -> None:
    proc = subprocess.run(  # noqa: S603
        [str(PG_BIN / exe), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"{exe} failed with exit code {proc.returncode}")


@pytest.fixture(scope="module")
def pg_cluster_18_3_1():
    """Start a disposable local PostgreSQL 18.6 cluster for Phase 18.3.1 tests."""
    if not RUN_LOCAL_PG:
        pytest.skip("Set NEXUS_RUN_LOCAL_PG_TESTS=1 to run PG 18.6 tests.")
    if not (PG_BIN / "initdb.exe").exists():
        pytest.skip("PostgreSQL 18.6 binaries not found.")

    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="nexus_pg18_3_1_") as tmp_dir:
        data_dir = Path(tmp_dir) / "data"
        log_file = Path(tmp_dir) / "postgres.log"
        _run_pg_cmd(
            "initdb.exe",
            ["-D", str(data_dir), "-U", "postgres", "-A", "trust", "--encoding=UTF8"],
        )
        _run_pg_cmd(
            "pg_ctl.exe",
            [
                "-D",
                str(data_dir),
                "-l",
                str(log_file),
                "-o",
                f"-p {port} -h 127.0.0.1",
                "start",
            ],
        )
        try:
            yield f"postgresql://postgres@127.0.0.1:{port}/postgres", port
        finally:
            _run_pg_cmd("pg_ctl.exe", ["-D", str(data_dir), "-m", "immediate", "stop"])


def _exec_sql_file(conn: psycopg.Connection, rel_path: str) -> None:
    conn.execute((REPO_ROOT / rel_path).read_text(encoding="utf-8"))


@pytest.mark.skipif(not RUN_LOCAL_PG, reason="Set NEXUS_RUN_LOCAL_PG_TESTS=1 to run PG 18.6 tests.")
def test_phase18_3_1_pooling_leakage_and_concurrent_atlas_budgets(
    pg_cluster_18_3_1: tuple[str, int],
) -> None:
    """Verify zero pooled-connection leakage and atomic concurrent ATLAS budget enforcement."""
    dsn, port = pg_cluster_18_3_1
    admin_uid = uuid.uuid4()
    ba_uid = uuid.uuid4()

    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    CREATE ROLE anon NOLOGIN NOINHERIT;
                END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    CREATE ROLE authenticated NOLOGIN NOINHERIT;
                END IF;
            END $$;

            CREATE SCHEMA IF NOT EXISTS auth;
            CREATE OR REPLACE FUNCTION auth.uid()
            RETURNS uuid LANGUAGE sql STABLE AS $$
                SELECT NULLIF(current_setting('request.jwt.claim.sub', true), '')::uuid;
            $$;

            CREATE TYPE public.app_user_role AS ENUM (
                'admin', 'business_analyst', 'risk_analyst', 'customer', 'unassigned'
            );
            CREATE TYPE public.app_account_status AS ENUM ('active', 'inactive', 'suspended');
            CREATE TABLE public.profiles (
                id UUID PRIMARY KEY,
                role public.app_user_role NOT NULL DEFAULT 'unassigned',
                account_status public.app_account_status NOT NULL DEFAULT 'active',
                customer_id TEXT
            );
            CREATE TABLE public.customers (
                customer_id TEXT PRIMARY KEY, full_name TEXT NOT NULL, segment TEXT
            );
            CREATE TABLE public.accounts (
                account_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES public.customers(customer_id),
                account_type TEXT DEFAULT 'savings',
                branch_city TEXT DEFAULT 'Mumbai',
                open_date DATE DEFAULT '2024-01-01',
                currency TEXT DEFAULT 'INR',
                status TEXT DEFAULT 'active'
            );
            CREATE TABLE public.merchants (
                merchant_id TEXT PRIMARY KEY, merchant_name TEXT NOT NULL,
                category TEXT NOT NULL, merchant_city TEXT
            );
            CREATE TABLE public.transactions (
                transaction_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES public.customers(customer_id),
                account_id TEXT NOT NULL REFERENCES public.accounts(account_id),
                merchant_id TEXT REFERENCES public.merchants(merchant_id),
                txn_datetime TIMESTAMPTZ NOT NULL,
                amount_inr NUMERIC NOT NULL,
                txn_type TEXT NOT NULL,
                category TEXT, status TEXT,
                is_international BIGINT DEFAULT 0, is_flagged BIGINT DEFAULT 0
            );
            CREATE TABLE public.fraud_alerts (
                alert_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES public.customers(customer_id),
                transaction_id TEXT REFERENCES public.transactions(transaction_id),
                fraud_type TEXT, rule_triggered TEXT, alert_status TEXT,
                loss_amount_inr NUMERIC DEFAULT 0, alert_date TIMESTAMPTZ DEFAULT NOW()
            );
            CREATE OR REPLACE FUNCTION public.is_active_user()
            RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
            SET search_path TO 'public', 'pg_temp' AS $$
            BEGIN
                RETURN auth.uid() IS NOT NULL AND EXISTS (
                    SELECT 1 FROM public.profiles
                    WHERE id = auth.uid() AND account_status = 'active'::public.app_account_status
                );
            END;
            $$;
            CREATE OR REPLACE FUNCTION public.is_admin()
            RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
            SET search_path TO 'public', 'pg_temp' AS $$
            BEGIN
                RETURN auth.uid() IS NOT NULL AND EXISTS (
                    SELECT 1 FROM public.profiles
                    WHERE id = auth.uid()
                      AND role = 'admin'::public.app_user_role
                      AND account_status = 'active'::public.app_account_status
                );
            END;
            $$;
            GRANT ALL ON public.customers, public.accounts, public.transactions,
                public.fraud_alerts, public.merchants TO anon, authenticated;
            """
        )
        for idx in range(1, 7):
            cid = f"CUST00{idx}"
            conn.execute(
                "INSERT INTO public.customers VALUES (%s, %s, 'retail')",
                (cid, f"Cust {idx}"),
            )
            conn.execute("INSERT INTO public.accounts VALUES (%s, %s)", (f"ACC00{idx}", cid))
        conn.execute(
            "INSERT INTO public.merchants VALUES ('M001', 'Alpha Mart', 'retail', 'Mumbai')"
        )
        conn.execute(
            "INSERT INTO public.transactions (transaction_id, customer_id, account_id, "
            "merchant_id, txn_datetime, amount_inr, txn_type) VALUES "
            "('TXN001', 'CUST001', 'ACC001', 'M001', '2026-01-15T10:00:00Z', 1500, 'debit')"
        )

        _exec_sql_file(conn, "PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql")
        _exec_sql_file(conn, "PHASE16_RLS_MIGRATION_DRAFT.sql")
        _exec_sql_file(conn, "migrations/0001_milestone1_agent_system_core.sql")
        _exec_sql_file(conn, "migrations/0002_milestone2_runtime_roles_and_rls.sql")
        _exec_sql_file(conn, "migrations/0003_milestone3_readonly_data_gateway.sql")
        _exec_sql_file(conn, "migrations/0004_phase18_2_public_function_hardening.sql")
        _exec_sql_file(conn, "migrations/0005_phase18_2_atlas_and_public_rls.sql")
        conn.execute("ALTER ROLE nexus_api_login WITH PASSWORD 'api_pw';")

    api_dsn = f"postgresql://nexus_api_login:api_pw@127.0.0.1:{port}/postgres"

    # 1. Pooled connection actor-context isolation (zero leakage across transactions)
    with psycopg.connect(api_dsn) as pooled_conn:
        with pooled_conn.transaction():
            pooled_conn.execute(
                "SELECT set_config('nexus.actor_user_id', %s, true)", (str(admin_uid),)
            )
            pooled_conn.execute("SELECT set_config('nexus.actor_role', 'admin', true)")
            assert pooled_conn.execute("SELECT COUNT(*) FROM public.customers").fetchone()[0] == 6

        with pooled_conn.transaction():
            # Next transaction on the SAME connection without set_config must see NULL actor
            assert (
                pooled_conn.execute("SELECT agent_system.current_actor_role()").fetchone()[0]
                is None
            )
            assert (
                pooled_conn.execute("SELECT agent_system.current_actor_user_id()").fetchone()[0]
                is None
            )
            assert pooled_conn.execute("SELECT COUNT(*) FROM public.customers").fetchone()[0] == 0

        # 2. Direct access to atlas_query_budgets / atlas_query_audit must be denied
        with pooled_conn.transaction(), pytest.raises(psycopg.errors.InsufficientPrivilege):
            pooled_conn.execute("SELECT COUNT(*) FROM agent_system.atlas_query_budgets")
        with pooled_conn.transaction(), pytest.raises(psycopg.errors.InsufficientPrivilege):
            pooled_conn.execute("SELECT COUNT(*) FROM agent_system.atlas_query_audit")

        # 3. Run 25 queries for ba_uid cleanly
        for _ in range(25):
            with pooled_conn.transaction():
                pooled_conn.execute(
                    "SELECT set_config('nexus.actor_user_id', %s, true)", (str(ba_uid),)
                )
                pooled_conn.execute(
                    "SELECT set_config('nexus.actor_role', 'business_analyst', true)"
                )
                pooled_conn.execute(
                    "SELECT * FROM agent_system.gw_get_merchant_analytics(NULL, NULL, NULL, NULL, 10)"  # noqa: E501
                )

    # 4. Concurrent budget enforcement: 10 concurrent requests when 25/30 used -> 5 pass, 5 fail
    def _run_concurrent_atlas(_idx: int) -> bool:
        with psycopg.connect(api_dsn) as c, c.transaction():
            c.execute("SELECT set_config('nexus.actor_user_id', %s, true)", (str(ba_uid),))
            c.execute("SELECT set_config('nexus.actor_role', 'business_analyst', true)")
            try:
                c.execute(
                    "SELECT * FROM agent_system.gw_get_customer_segments(NULL, NULL, NULL, 5)"
                )
                return True
            except psycopg.errors.ProgramLimitExceeded:
                return False

    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(_run_concurrent_atlas, range(10)))

    assert outcomes.count(True) == 5
    assert outcomes.count(False) == 5

    # Admin (different actor_user_id) still has full independent budget
    with psycopg.connect(api_dsn) as c, c.transaction():
        c.execute("SELECT set_config('nexus.actor_user_id', %s, true)", (str(admin_uid),))
        c.execute("SELECT set_config('nexus.actor_role', 'admin', true)")
        assert (
            len(
                c.execute(
                    "SELECT * FROM agent_system.gw_get_customer_segments(NULL, NULL, NULL, 5)"
                ).fetchall()
            )
            == 1
        )

    # 5. Verify non-PII audit records and clean rollback
    with psycopg.connect(dsn, autocommit=True) as conn:
        audit_rows = conn.execute(
            "SELECT function_name, length(query_fingerprint) FROM agent_system.atlas_query_audit"
        ).fetchall()
        assert len(audit_rows) == 31  # 25 + 5 succeeded concurrent + 1 admin
        assert all(row[1] == 32 for row in audit_rows)

        _exec_sql_file(conn, "scripts/db/rollback_phase18_2_public_policies.sql")
        _exec_sql_file(conn, "scripts/db/rollback_agent_system.sql")
        _exec_sql_file(conn, "scripts/db/rollback_nexus_roles.sql")
        _exec_sql_file(conn, "PHASE16_RLS_ROLLBACK_DRAFT.sql")
        assert conn.execute(
            "SELECT EXISTS (SELECT 1 FROM information_schema.schemata "
            "WHERE schema_name = 'agent_system')"
        ).fetchone()[0] is False
        assert datetime.now(UTC) is not None
