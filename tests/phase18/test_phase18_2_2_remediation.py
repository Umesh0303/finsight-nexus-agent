"""Phase 18.2.2 security gap remediation tests (offline + disposable PG 18.6)."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import tempfile
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
import pytest
from pydantic import SecretStr
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase

PG_BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_LOCAL_PG = os.environ.get("NEXUS_RUN_LOCAL_PG_TESTS") == "1"


def test_settings_require_separate_worker_dsn_in_staging_and_production() -> None:
    """Staging/production worker mode must fail closed without a distinct worker DSN."""
    with pytest.raises(ValueError, match="worker_database_url must be configured separately"):
        Settings(
            _env_file=None,
            environment="staging",
            persistence_backend="postgres",
            task_execution_mode="worker",
            database_url=SecretStr("postgresql://nexus_api_login:pw@db.example:5432/postgres"),
            worker_database_url=SecretStr(""),
        )

    with pytest.raises(ValueError, match="separate login identity"):
        Settings(
            _env_file=None,
            environment="production",
            persistence_backend="postgres",
            task_execution_mode="worker",
            database_url=SecretStr("postgresql://nexus_api_login:pw@db.example:5432/postgres"),
            worker_database_url=SecretStr(
                "postgresql://nexus_api_login:pw@db.example:5432/postgres"
            ),
        )

    ok = Settings(
        _env_file=None,
        environment="production",
        persistence_backend="postgres",
        task_execution_mode="worker",
        database_url=SecretStr("postgresql://nexus_api_login:pw@db.example:5432/postgres"),
        worker_database_url=SecretStr("postgresql://nexus_worker_login:pw2@db.example:5432/postgres"),
    )
    assert ok.worker_database_url.get_secret_value() != ok.database_url.get_secret_value()


def test_phase16_rls_draft_denies_customer_access() -> None:
    """Verify PHASE16_RLS_MIGRATION_DRAFT.sql removes all customer SELECT policies."""
    rls_sql = (REPO_ROOT / "PHASE16_RLS_MIGRATION_DRAFT.sql").read_text(encoding="utf-8")
    non_comment = "\n".join(
        line for line in rls_sql.splitlines() if not line.lstrip().startswith("--")
    )
    for forbidden in (
        "p_customers_own_select",
        "p_accounts_own_select",
        "p_transactions_own_select",
        "'business_analyst', 'customer'",
    ):
        assert forbidden not in non_comment


def test_atlas_sql_requires_actor_uid_and_window_width() -> None:
    """Verify 0005 ATLAS SQL enforces current_actor_user_id() and 7-day date window."""
    atlas_sql = (REPO_ROOT / "migrations/0005_phase18_2_atlas_and_public_rls.sql").read_text(
        encoding="utf-8"
    )
    assert (
        atlas_sql.count("agent_system.current_actor_user_id() IS NULL") == 2
        or atlas_sql.count("v_actor_id UUID := agent_system.current_actor_user_id();") == 2
    )
    assert "(p_end_date - p_start_date) < 6" in atlas_sql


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
def pg_cluster_18_2_2():
    """Start a disposable local PostgreSQL 18.6 cluster for Phase 18.2.2 tests."""
    if not RUN_LOCAL_PG:
        pytest.skip("Set NEXUS_RUN_LOCAL_PG_TESTS=1 to run PG 18.6 tests.")
    if not (PG_BIN / "initdb.exe").exists():
        pytest.skip("PostgreSQL 18.6 binaries not found.")

    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="nexus_pg18_2_2_") as tmp_dir:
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
def test_phase18_2_2_full_security_remediation_in_postgres(
    pg_cluster_18_2_2: tuple[str, int],
) -> None:
    """Verify customer denial, cross-role SET ROLE denial, runtime identity, ATLAS, and triggers."""
    dsn, port = pg_cluster_18_2_2
    admin_uid = uuid.uuid4()
    ba_uid = uuid.uuid4()
    risk_uid = uuid.uuid4()
    cust_uid = uuid.uuid4()
    unassigned_uid = uuid.uuid4()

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
                category TEXT,
                status TEXT,
                is_international BIGINT DEFAULT 0,
                is_flagged BIGINT DEFAULT 0
            );
            CREATE TABLE public.fraud_alerts (
                alert_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES public.customers(customer_id),
                transaction_id TEXT REFERENCES public.transactions(transaction_id),
                fraud_type TEXT, rule_triggered TEXT, alert_status TEXT,
                loss_amount_inr NUMERIC DEFAULT 0, alert_date TIMESTAMPTZ DEFAULT NOW()
            );
            CREATE TABLE public.rag_documents (
                id UUID PRIMARY KEY, title TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE TABLE public.rag_audit (
                id UUID PRIMARY KEY, event TEXT NOT NULL
            );
            CREATE TABLE public.login_history (
                id UUID PRIMARY KEY, user_id UUID NOT NULL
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

            CREATE OR REPLACE FUNCTION public.handle_rag_document_updated_at()
            RETURNS trigger LANGUAGE plpgsql SET search_path TO 'public', 'pg_temp' AS $$
            BEGIN
                NEW.updated_at = NOW();
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER trg_rag_documents_updated_at
            BEFORE UPDATE ON public.rag_documents FOR EACH ROW
            EXECUTE FUNCTION public.handle_rag_document_updated_at();

            CREATE OR REPLACE FUNCTION public.prevent_immutable_mutation()
            RETURNS trigger LANGUAGE plpgsql SET search_path TO 'public', 'pg_temp' AS $$
            BEGIN
                RAISE EXCEPTION 'Immutable audit/history table cannot be modified or deleted.';
            END;
            $$;
            CREATE TRIGGER trg_rag_audit_immutable
            BEFORE UPDATE OR DELETE ON public.rag_audit FOR EACH ROW
            EXECUTE FUNCTION public.prevent_immutable_mutation();
            CREATE TRIGGER trg_login_history_immutable
            BEFORE UPDATE OR DELETE ON public.login_history FOR EACH ROW
            EXECUTE FUNCTION public.prevent_immutable_mutation();

            CREATE OR REPLACE FUNCTION public.protect_profile_role_and_delete()
            RETURNS trigger LANGUAGE plpgsql SET search_path TO 'public', 'pg_temp' AS $$
            BEGIN
                IF TG_OP = 'DELETE' THEN
                    RAISE EXCEPTION 'Profile deletion is prohibited.';
                END IF;
                IF NEW.role IS DISTINCT FROM OLD.role AND NOT public.is_admin() THEN
                    RAISE EXCEPTION 'Non-admin cannot change profile role.';
                END IF;
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER trg_profiles_protect
            BEFORE UPDATE OR DELETE ON public.profiles FOR EACH ROW
            EXECUTE FUNCTION public.protect_profile_role_and_delete();

            CREATE OR REPLACE FUNCTION public.normalize_canonical_customer_id(raw_id TEXT)
            RETURNS TEXT LANGUAGE sql IMMUTABLE SET search_path TO 'public', 'pg_temp' AS $$
                SELECT UPPER(BTRIM(raw_id));
            $$;
            CREATE OR REPLACE FUNCTION public.current_authenticated_customer_id()
            RETURNS TEXT LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path TO 'public', 'pg_temp' AS $$
                SELECT p.customer_id FROM public.profiles p
                WHERE p.id = auth.uid() AND p.account_status = 'active'::public.app_account_status;
            $$;

            GRANT ALL ON public.customers, public.accounts, public.transactions,
                public.fraud_alerts, public.merchants TO anon, authenticated;
            GRANT SELECT, UPDATE ON public.profiles TO authenticated;
            GRANT SELECT, INSERT, UPDATE ON public.rag_documents TO authenticated;
            GRANT SELECT, INSERT, UPDATE, DELETE ON public.rag_audit, public.login_history
                TO authenticated;
            """
        )

        conn.execute(
            """
            INSERT INTO public.profiles (id, role, account_status, customer_id) VALUES
                (%s, 'admin', 'active', NULL),
                (%s, 'business_analyst', 'active', NULL),
                (%s, 'risk_analyst', 'active', NULL),
                (%s, 'customer', 'active', 'CUST001'),
                (%s, 'unassigned', 'active', NULL)
            """,
            (admin_uid, ba_uid, risk_uid, cust_uid, unassigned_uid),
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
            """
            INSERT INTO public.transactions (
                transaction_id, customer_id, account_id, merchant_id,
                txn_datetime, amount_inr, txn_type
            ) VALUES ('TXN001', 'CUST001', 'ACC001', 'M001', '2026-01-15T10:00:00Z', 1500, 'debit')
            """
        )
        conn.execute(
            "INSERT INTO public.fraud_alerts (alert_id, customer_id, transaction_id) "
            "VALUES ('FA001', 'CUST001', 'TXN001')"
        )
        rag_id = uuid.uuid4()
        audit_id = uuid.uuid4()
        hist_id = uuid.uuid4()
        conn.execute(
            "INSERT INTO public.rag_documents VALUES (%s, 'Doc', %s)",
            (rag_id, datetime(2025, 1, 1, tzinfo=UTC)),
        )
        conn.execute("INSERT INTO public.rag_audit VALUES (%s, 'ingest')", (audit_id,))
        conn.execute("INSERT INTO public.login_history VALUES (%s, %s)", (hist_id, cust_uid))

        _exec_sql_file(conn, "PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql")
        _exec_sql_file(conn, "PHASE16_RLS_MIGRATION_DRAFT.sql")
        _exec_sql_file(conn, "migrations/0001_milestone1_agent_system_core.sql")
        _exec_sql_file(conn, "migrations/0002_milestone2_runtime_roles_and_rls.sql")
        _exec_sql_file(conn, "migrations/0003_milestone3_readonly_data_gateway.sql")
        _exec_sql_file(conn, "migrations/0004_phase18_2_public_function_hardening.sql")
        _exec_sql_file(conn, "migrations/0005_phase18_2_atlas_and_public_rls.sql")

        conn.execute("ALTER ROLE nexus_api_login WITH PASSWORD 'api_pw';")
        conn.execute("ALTER ROLE nexus_worker_login WITH PASSWORD 'worker_pw';")

        # 1. Verify all 6 PostgREST roles under PHASE16_RLS_MIGRATION_DRAFT.sql
        for uid, expected_tables in [
            (admin_uid, {"customers": 6, "accounts": 6, "transactions": 1, "fraud_alerts": 1, "merchants": 1}),  # noqa: E501
            (ba_uid, {"customers": 0, "accounts": 0, "transactions": 0, "fraud_alerts": 0, "merchants": 1}),  # noqa: E501
            (risk_uid, {"customers": 0, "accounts": 0, "transactions": 0, "fraud_alerts": 0, "merchants": 0}),  # noqa: E501
            (cust_uid, {"customers": 0, "accounts": 0, "transactions": 0, "fraud_alerts": 0, "merchants": 0}),  # noqa: E501
            (unassigned_uid, {"customers": 0, "accounts": 0, "transactions": 0, "fraud_alerts": 0, "merchants": 0}),  # noqa: E501
        ]:
            with conn.transaction():
                conn.execute("SET LOCAL ROLE authenticated")
                conn.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", (str(uid),))
                for tbl, count in expected_tables.items():
                    got = conn.execute(f"SELECT COUNT(*) FROM public.{tbl}").fetchone()[0]  # noqa: S608
                    assert got == count

        with conn.transaction():
            conn.execute("SET LOCAL ROLE anon")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT COUNT(*) FROM public.customers")

        # 2. Verify existing RAG & profile triggers/protections still hold
        for stmt, params, exc_cls, pattern in [
            ("UPDATE public.rag_audit SET event = 'tamper'", None, psycopg.errors.RaiseException, "Immutable"),  # noqa: E501
            ("DELETE FROM public.login_history", None, psycopg.errors.RaiseException, "Immutable"),
            (
                "UPDATE public.profiles SET role = 'admin' WHERE id = %s",
                (cust_uid,),
                psycopg.errors.RaiseException,
                "Non-admin",
            ),
            (
                "DELETE FROM public.profiles WHERE id = %s",
                (cust_uid,),
                psycopg.errors.InsufficientPrivilege,
                None,
            ),
        ]:
            with conn.transaction():
                conn.execute("SET LOCAL ROLE authenticated")
                conn.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", (str(cust_uid),))  # noqa: E501
                with pytest.raises(exc_cls, match=pattern):
                    conn.execute(stmt, params)

    # 3. Cross-role SET ROLE denial + missing actor_user_id + narrow-window ATLAS check
    api_dsn = f"postgresql://nexus_api_login:api_pw@127.0.0.1:{port}/postgres"
    worker_dsn = f"postgresql://nexus_worker_login:worker_pw@127.0.0.1:{port}/postgres"

    with psycopg.connect(api_dsn) as api_conn:
        with api_conn.transaction(), pytest.raises(psycopg.errors.InsufficientPrivilege):
            api_conn.execute("SET LOCAL ROLE nexus_worker_role")

        # Missing actor_user_id even with spoofed actor_role='admin' -> rejected
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_role', 'admin', true)")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                api_conn.execute(
                    "SELECT * FROM agent_system.gw_get_merchant_analytics(NULL, NULL, NULL, NULL, 10)"  # noqa: E501
                )

        # Admin with valid actor_user_id succeeds, but <7 day window on segments is rejected
        with api_conn.transaction():
            api_conn.execute(
                "SELECT set_config('nexus.actor_user_id', %s, true)", (str(admin_uid),)
            )
            api_conn.execute("SELECT set_config('nexus.actor_role', 'admin', true)")
            assert (
                len(
                    api_conn.execute(
                        "SELECT * FROM agent_system.gw_get_merchant_analytics(NULL, NULL, NULL, NULL, 10)"  # noqa: E501
                    ).fetchall()
                )
                == 1
            )
            with pytest.raises(psycopg.errors.RaiseException, match="at least 7 days"):
                api_conn.execute(
                    "SELECT * FROM agent_system.gw_get_customer_segments(NULL, %s, %s, 5)",
                    (date(2026, 1, 15), date(2026, 1, 16)),
                )

    with (
        psycopg.connect(worker_dsn) as worker_conn,
        worker_conn.transaction(),
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        worker_conn.execute("SET LOCAL ROLE nexus_api_role")

    # 4. Python PostgresDatabase.verify_non_privileged_runtime_role() checks
    async def _check_python_db_identity() -> None:
        ok_api_settings = Settings(
            _env_file=None,
            persistence_backend="postgres",
            database_url=SecretStr(api_dsn),
            worker_database_url=SecretStr(worker_dsn),
        )
        api_db = PostgresDatabase(ok_api_settings, role="api")
        await api_db.open()
        try:
            assert await api_db.verify_non_privileged_runtime_role() == "nexus_api_login"
        finally:
            await api_db.close()

        worker_db = PostgresDatabase(ok_api_settings, role="worker")
        await worker_db.open()
        try:
            assert await worker_db.verify_non_privileged_runtime_role() == "nexus_worker_login"
        finally:
            await worker_db.close()

        # Swapped DSNs must fail closed
        bad_api_settings = Settings(
            _env_file=None,
            persistence_backend="postgres",
            database_url=SecretStr(worker_dsn),
            worker_database_url=SecretStr(api_dsn),
        )
        bad_api_db = PostgresDatabase(bad_api_settings, role="api")
        await bad_api_db.open()
        try:
            with pytest.raises(RuntimeError, match="worker database identity"):
                await bad_api_db.verify_non_privileged_runtime_role()
        finally:
            await bad_api_db.close()

        bad_worker_db = PostgresDatabase(bad_api_settings, role="worker")
        await bad_worker_db.open()
        try:
            with pytest.raises(RuntimeError, match="API database identity"):
                await bad_worker_db.verify_non_privileged_runtime_role()
        finally:
            await bad_worker_db.close()

    asyncio.run(_check_python_db_identity(), loop_factory=asyncio.SelectorEventLoop)

    # 5. Clean rollback without CASCADE
    with psycopg.connect(dsn, autocommit=True) as conn:
        _exec_sql_file(conn, "scripts/db/rollback_phase18_2_public_policies.sql")
        _exec_sql_file(conn, "scripts/db/rollback_agent_system.sql")
        _exec_sql_file(conn, "scripts/db/rollback_nexus_roles.sql")
        _exec_sql_file(conn, "PHASE16_RLS_ROLLBACK_DRAFT.sql")
        assert conn.execute("SELECT COUNT(*) FROM public.profiles").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM public.rag_audit").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM public.login_history").fetchone()[0] == 1
