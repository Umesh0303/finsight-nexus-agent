"""Phase 18.3.4 consecutive migration double-run and idempotency test in PG 18.6."""

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
from pathlib import Path

import psycopg
import pytest

PG_BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_LOCAL_PG = os.environ.get("NEXUS_RUN_LOCAL_PG_TESTS") == "1"

pytestmark = pytest.mark.skipif(
    not RUN_LOCAL_PG,
    reason="Set NEXUS_RUN_LOCAL_PG_TESTS=1 to run disposable PostgreSQL 18.6 tests.",
)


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
def pg_cluster_18_3_4():
    """Start a disposable local PostgreSQL 18.6 cluster for Phase 18.3.4 tests."""
    if not (PG_BIN / "initdb.exe").exists():
        pytest.skip("PostgreSQL 18.6 binaries not found.")

    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="nexus_pg18_3_4_") as tmp_dir:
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
            yield f"postgresql://postgres@127.0.0.1:{port}/postgres"
        finally:
            _run_pg_cmd("pg_ctl.exe", ["-D", str(data_dir), "-m", "immediate", "stop"])


def _snapshot_state(conn: psycopg.Connection) -> dict[str, object]:
    roles = conn.execute(
        """
        SELECT r.rolname, r.rolcanlogin, r.rolsuper, r.rolbypassrls,
               ARRAY(
                   SELECT m_role.rolname
                   FROM pg_auth_members am
                   JOIN pg_roles m_role ON m_role.oid = am.roleid
                   WHERE am.member = r.oid
                   ORDER BY m_role.rolname
               )
        FROM pg_roles r
        WHERE r.rolname LIKE 'nexus_%'
        ORDER BY r.rolname
        """
    ).fetchall()

    policies = conn.execute(
        """
        SELECT schemaname, tablename, policyname, cmd, roles::text[]
        FROM pg_policies
        WHERE schemaname IN ('public', 'agent_system')
        ORDER BY schemaname, tablename, policyname
        """
    ).fetchall()

    triggers = conn.execute(
        """
        SELECT n.nspname, c.relname, t.tgname, t.tgenabled
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE NOT t.tgisinternal AND n.nspname IN ('public', 'agent_system')
        ORDER BY n.nspname, c.relname, t.tgname
        """
    ).fetchall()

    table_privs = conn.execute(
        """
        SELECT grantee, table_schema, table_name, privilege_type
        FROM information_schema.table_privileges
        WHERE table_schema IN ('public', 'agent_system')
          AND grantee IN ('anon', 'authenticated', 'PUBLIC', 'nexus_api_role', 'nexus_worker_role')
        ORDER BY grantee, table_schema, table_name, privilege_type
        """
    ).fetchall()

    functions = conn.execute(
        """
        SELECT n.nspname, p.proname, r.rolname AS owner_name, p.prosecdef
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        JOIN pg_roles r ON r.oid = p.proowner
        WHERE n.nspname IN ('public', 'agent_system')
        ORDER BY n.nspname, p.proname
        """
    ).fetchall()

    constraints = conn.execute(
        """
        SELECT n.nspname, c.relname, con.conname
        FROM pg_constraint con
        JOIN pg_class c ON c.oid = con.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'agent_system'
        ORDER BY c.relname, con.conname
        """
    ).fetchall()

    return {
        "roles": roles,
        "policies": policies,
        "triggers": triggers,
        "table_privs": table_privs,
        "functions": functions,
        "constraints": constraints,
    }


def test_consecutive_double_run_migration_idempotency(pg_cluster_18_3_4: str) -> None:
    """Execute the full Phase 18 migration sequence twice consecutively and compare state."""
    sequence = [
        "PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql",
        "PHASE16_RLS_MIGRATION_DRAFT.sql",
        "migrations/0001_milestone1_agent_system_core.sql",
        "migrations/0002_milestone2_runtime_roles_and_rls.sql",
        "migrations/0003_milestone3_readonly_data_gateway.sql",
        "migrations/0004_phase18_2_public_function_hardening.sql",
        "migrations/0005_phase18_2_atlas_and_public_rls.sql",
    ]

    with psycopg.connect(pg_cluster_18_3_4, autocommit=True) as conn:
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
                id UUID PRIMARY KEY, role public.app_user_role NOT NULL DEFAULT 'unassigned',
                account_status public.app_account_status NOT NULL DEFAULT 'active',
                customer_id TEXT
            );
            CREATE TABLE public.customers (
                customer_id TEXT PRIMARY KEY, full_name TEXT NOT NULL, segment TEXT
            );
            CREATE TABLE public.accounts (
                account_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES public.customers(customer_id),
                account_type TEXT DEFAULT 'savings', branch_city TEXT DEFAULT 'Mumbai',
                open_date DATE DEFAULT '2024-01-01', currency TEXT DEFAULT 'INR',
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
                txn_datetime TIMESTAMPTZ NOT NULL, amount_inr NUMERIC NOT NULL,
                txn_type TEXT NOT NULL, category TEXT, status TEXT,
                is_international BIGINT DEFAULT 0, is_flagged BIGINT DEFAULT 0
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
            BEGIN NEW.updated_at = NOW(); RETURN NEW; END;
            $$;
            CREATE TRIGGER trg_rag_documents_updated_at
            BEFORE UPDATE ON public.rag_documents FOR EACH ROW
            EXECUTE FUNCTION public.handle_rag_document_updated_at();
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
            """
        )

        # Run 1: Full sequence (Phase 16 pre-migration + RLS -> 0001..0005)
        for rel_path in sequence:
            conn.execute((REPO_ROOT / rel_path).read_text(encoding="utf-8"))
        snap_after_first = _snapshot_state(conn)

        # PHASE16_RLS_MIGRATION_DRAFT.sql is intentionally one-time once 0005 adds p_nexus_*
        with pytest.raises(psycopg.errors.RaiseException, match="unexpected RLS policy"):
            conn.execute(
                (REPO_ROOT / "PHASE16_RLS_MIGRATION_DRAFT.sql").read_text(encoding="utf-8")
            )
        conn.rollback()

        # Run 2: Consecutive re-execution of ACL reconciliation + 0001..0005 must be idempotent
        for rel_path in [
            "PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql",
            "migrations/0001_milestone1_agent_system_core.sql",
            "migrations/0002_milestone2_runtime_roles_and_rls.sql",
            "migrations/0003_milestone3_readonly_data_gateway.sql",
            "migrations/0004_phase18_2_public_function_hardening.sql",
            "migrations/0005_phase18_2_atlas_and_public_rls.sql",
        ]:
            conn.execute((REPO_ROOT / rel_path).read_text(encoding="utf-8"))
        snap_after_second = _snapshot_state(conn)

        assert snap_after_second == snap_after_first

        # Clean rollback without CASCADE
        for rb in (
            "scripts/db/rollback_phase18_2_public_policies.sql",
            "scripts/db/rollback_agent_system.sql",
            "scripts/db/rollback_nexus_roles.sql",
            "PHASE16_RLS_ROLLBACK_DRAFT.sql",
        ):
            conn.execute((REPO_ROOT / rb).read_text(encoding="utf-8"))
