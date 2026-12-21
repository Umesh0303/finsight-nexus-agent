"""Disposable PostgreSQL 18.6 integration tests for Phase 18.2 SQL migrations."""

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
import pytest

PG_BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
REPO_ROOT = Path(__file__).resolve().parents[2]

RUN_LOCAL_PG = os.environ.get("NEXUS_RUN_LOCAL_PG_TESTS") == "1"

pytestmark = pytest.mark.skipif(
    not RUN_LOCAL_PG,
    reason="Set NEXUS_RUN_LOCAL_PG_TESTS=1 to run disposable PostgreSQL 18.6 integration tests.",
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
def pg_cluster():
    """Start a disposable local PostgreSQL 18.6 cluster for Phase 18.2 tests."""
    if not (PG_BIN / "initdb.exe").exists():
        pytest.skip("PostgreSQL 18.6 binaries not found at C:\\Program Files\\PostgreSQL\\18\\bin")

    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="nexus_pg18_2_") as tmp_dir:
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
            dsn = f"postgresql://postgres@127.0.0.1:{port}/postgres"
            yield dsn, port
        finally:
            _run_pg_cmd("pg_ctl.exe", ["-D", str(data_dir), "-m", "immediate", "stop"])


def _bootstrap_supabase_like_schema(conn: psycopg.Connection) -> tuple[uuid.UUID, uuid.UUID]:
    """Create synthetic Supabase-like roles, schemas, tables, functions, and data."""
    admin_uid = uuid.uuid4()
    ba_uid = uuid.uuid4()
    cust_uid = uuid.uuid4()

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
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
                CREATE ROLE service_role NOLOGIN NOINHERIT BYPASSRLS;
            END IF;
        END $$;

        CREATE SCHEMA IF NOT EXISTS auth;
        CREATE OR REPLACE FUNCTION auth.uid()
        RETURNS uuid
        LANGUAGE sql
        STABLE
        AS $$
            SELECT NULLIF(current_setting('request.jwt.claim.sub', true), '')::uuid;
        $$;

        CREATE TYPE public.app_user_role AS ENUM (
            'admin', 'business_analyst', 'risk_analyst', 'customer', 'unassigned'
        );
        CREATE TYPE public.app_account_status AS ENUM (
            'active', 'inactive', 'suspended'
        );

        CREATE TABLE public.profiles (
            id UUID PRIMARY KEY,
            display_name TEXT,
            full_name TEXT,
            email TEXT,
            role public.app_user_role NOT NULL DEFAULT 'unassigned',
            account_status public.app_account_status NOT NULL DEFAULT 'active',
            customer_id TEXT
        );

        CREATE TABLE public.customers (
            customer_id TEXT PRIMARY KEY,
            full_name TEXT NOT NULL,
            gender TEXT,
            date_of_birth DATE,
            age_band TEXT,
            city TEXT,
            state TEXT,
            pincode BIGINT,
            occupation TEXT,
            income_band TEXT,
            segment TEXT,
            kyc_status TEXT,
            customer_since DATE,
            is_active BIGINT DEFAULT 1
        );

        CREATE TABLE public.accounts (
            account_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL REFERENCES public.customers(customer_id),
            account_type TEXT,
            branch_city TEXT,
            open_date DATE,
            status TEXT,
            currency TEXT DEFAULT 'INR'
        );

        CREATE TABLE public.merchants (
            merchant_id TEXT PRIMARY KEY,
            merchant_name TEXT NOT NULL,
            category TEXT NOT NULL,
            merchant_city TEXT,
            risk_tier TEXT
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
            fraud_type TEXT,
            rule_triggered TEXT,
            alert_status TEXT,
            severity TEXT NOT NULL,
            loss_amount_inr NUMERIC DEFAULT 0,
            alert_date TIMESTAMPTZ DEFAULT NOW()
        );

        CREATE TABLE public.rag_documents (
            id UUID PRIMARY KEY,
            title TEXT NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE OR REPLACE FUNCTION public.is_active_user()
        RETURNS boolean
        LANGUAGE plpgsql
        STABLE SECURITY DEFINER
        SET search_path TO 'public', 'pg_temp'
        AS $$
        BEGIN
            IF auth.uid() IS NULL THEN
                RETURN false;
            END IF;
            RETURN EXISTS (
                SELECT 1 FROM public.profiles
                WHERE id = auth.uid() AND account_status = 'active'::public.app_account_status
            );
        END;
        $$;

        CREATE OR REPLACE FUNCTION public.is_admin()
        RETURNS boolean
        LANGUAGE plpgsql
        STABLE SECURITY DEFINER
        SET search_path TO 'public', 'pg_temp'
        AS $$
        BEGIN
            IF auth.uid() IS NULL THEN
                RETURN false;
            END IF;
            RETURN EXISTS (
                SELECT 1 FROM public.profiles
                WHERE id = auth.uid()
                  AND role = 'admin'::public.app_user_role
                  AND account_status = 'active'::public.app_account_status
            );
        END;
        $$;

        CREATE OR REPLACE FUNCTION public.handle_rag_document_updated_at()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path TO 'public', 'pg_temp'
        AS $$
        BEGIN
            NEW.updated_at = NOW();
            RETURN NEW;
        END;
        $$;

        CREATE TRIGGER trg_rag_documents_updated_at
        BEFORE UPDATE ON public.rag_documents
        FOR EACH ROW
        EXECUTE FUNCTION public.handle_rag_document_updated_at();

        CREATE OR REPLACE FUNCTION public.normalize_canonical_customer_id(raw_id TEXT)
        RETURNS TEXT
        LANGUAGE sql
        IMMUTABLE
        SET search_path TO 'public', 'pg_temp'
        AS $$
            SELECT UPPER(BTRIM(raw_id));
        $$;

        CREATE OR REPLACE FUNCTION public.current_authenticated_customer_id()
        RETURNS TEXT
        LANGUAGE sql
        STABLE SECURITY DEFINER
        SET search_path TO 'public', 'pg_temp'
        AS $$
            SELECT p.customer_id
            FROM public.profiles p
            WHERE p.id = auth.uid()
              AND p.account_status = 'active'::public.app_account_status;
        $$;

        ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.customers ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.accounts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.transactions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.fraud_alerts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.merchants ENABLE ROW LEVEL SECURITY;

        -- Simulate broad initial Query 1 & 2 privileges on the 5 financial tables
        GRANT ALL ON public.customers, public.accounts, public.transactions,
            public.fraud_alerts, public.merchants TO anon, authenticated, service_role;
        GRANT SELECT, INSERT, UPDATE ON public.rag_documents TO authenticated;
        """
    )

    # Seed profiles
    conn.execute(
        """
        INSERT INTO public.profiles (
            id, display_name, full_name, email, role, account_status, customer_id
        )
        VALUES
            (%s, 'Admin', 'Admin User', 'admin@example.com', 'admin', 'active', NULL),
            (%s, 'BA', 'Business Analyst', 'ba@example.com', 'business_analyst', 'active', NULL),
            (%s, 'Cust', 'Customer One', 'cust1@example.com', 'customer', 'active', 'CUST001')
        """,
        (admin_uid, ba_uid, cust_uid),
    )

    # Seed 6 customers in 'retail' (meets k>=5) and 2 in 'vip' (suppressed by k>=5)
    for idx in range(1, 7):
        cid = f"CUST00{idx}"
        conn.execute(
            """
            INSERT INTO public.customers (
                customer_id, full_name, segment, income_band, age_band, city, state, is_active
            )
            VALUES (%s, %s, 'retail', 'mid', '26-35', 'Mumbai', 'MH', 1)
            """,
            (cid, f"Retail Customer {idx}"),
        )
        conn.execute(
            """
            INSERT INTO public.accounts (
                account_id, customer_id, account_type, branch_city, open_date, status
            )
            VALUES (%s, %s, 'savings', 'Mumbai', '2024-01-01', 'active')
            """,
            (f"ACC00{idx}", cid),
        )

    for idx in range(7, 9):
        cid = f"CUST00{idx}"
        conn.execute(
            """
            INSERT INTO public.customers (
                customer_id, full_name, segment, income_band, age_band, city, state, is_active
            )
            VALUES (%s, %s, 'vip', 'high', '36-45', 'Delhi', 'DL', 1)
            """,
            (cid, f"VIP Customer {idx}"),
        )
        conn.execute(
            """
            INSERT INTO public.accounts (
                account_id, customer_id, account_type, branch_city, open_date, status
            )
            VALUES (%s, %s, 'current', 'Delhi', '2024-02-01', 'active')
            """,
            (f"ACC00{idx}", cid),
        )

    conn.execute(
        """
        INSERT INTO public.merchants (
            merchant_id, merchant_name, category, merchant_city, risk_tier
        )
        VALUES
            ('M001', 'Alpha Mart', 'retail', 'Mumbai', 'low'),
            ('M002', 'Beta Travel', 'travel', 'Delhi', 'medium')
        """
    )

    conn.execute(
        """
        INSERT INTO public.transactions (
            transaction_id, customer_id, account_id, merchant_id,
            txn_datetime, amount_inr, txn_type, category, status
        )
        VALUES
            ('TXN001', 'CUST001', 'ACC001', 'M001', '2026-01-15T10:00:00Z', 1500.00,
             'debit', 'retail', 'completed'),
            ('TXN002', 'CUST002', 'ACC002', 'M001', '2026-01-16T11:00:00Z', 2500.00,
             'debit', 'retail', 'completed'),
            ('TXN003', 'CUST007', 'ACC007', 'M002', '2026-01-17T12:00:00Z', 10000.00,
             'debit', 'travel', 'completed')
        """
    )

    conn.execute(
        """
        INSERT INTO public.fraud_alerts (
            alert_id, customer_id, transaction_id, fraud_type,
            rule_triggered, alert_status, severity, loss_amount_inr
        )
        VALUES (
            'FA001', 'CUST007', 'TXN003', 'high_value', 'RULE_01', 'open', 'high', 10000.00
        )
        """
    )

    conn.execute(
        """
        INSERT INTO public.rag_documents (id, title, updated_at)
        VALUES (%s, 'Policy Doc', %s)
        """,
        (uuid.uuid4(), datetime(2025, 1, 1, tzinfo=UTC)),
    )
    return admin_uid, ba_uid


def _exec_sql_file(conn: psycopg.Connection, rel_path: str) -> None:
    sql_text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    conn.execute(sql_text)


def test_phase18_2_migrations_and_rollback(pg_cluster: tuple[str, int]) -> None:
    """Verify Phase 16 ACLs, 0001-0004 migrations, security invariants, and rollback."""
    dsn, port = pg_cluster

    with psycopg.connect(dsn, autocommit=True) as conn:
        _bootstrap_supabase_like_schema(conn)

        # 1. Execute ACL reconciliation and Phase 16 RLS migration
        _exec_sql_file(conn, "PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql")

        # Verify zero table-level DML/REFERENCES/TRIGGER for anon/authenticated
        bad_table_privs = conn.execute(
            """
            SELECT grantee, table_name, privilege_type
            FROM information_schema.table_privileges
            WHERE table_schema = 'public'
              AND table_name IN (
                  'customers', 'accounts', 'transactions', 'fraud_alerts', 'merchants'
              )
              AND grantee IN ('anon', 'authenticated', 'PUBLIC')
              AND privilege_type IN (
                  'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'
              )
            """
        ).fetchall()
        assert bad_table_privs == []

        # Verify zero column-level INSERT/UPDATE/REFERENCES for anon/authenticated
        bad_col_privs = conn.execute(
            """
            SELECT grantee, table_name, column_name, privilege_type
            FROM information_schema.column_privileges
            WHERE table_schema = 'public'
              AND table_name IN (
                  'customers', 'accounts', 'transactions', 'fraud_alerts', 'merchants'
              )
              AND grantee IN ('anon', 'authenticated', 'PUBLIC')
              AND privilege_type IN ('INSERT', 'UPDATE', 'REFERENCES')
            """
        ).fetchall()
        assert bad_col_privs == []

        _exec_sql_file(conn, "PHASE16_RLS_MIGRATION_DRAFT.sql")

        # 2. Execute NEXUS migrations 0001 -> 0002 -> 0003 -> 0004 -> 0005
        _exec_sql_file(conn, "migrations/0001_milestone1_agent_system_core.sql")
        _exec_sql_file(conn, "migrations/0002_milestone2_runtime_roles_and_rls.sql")
        _exec_sql_file(conn, "migrations/0003_milestone3_readonly_data_gateway.sql")
        _exec_sql_file(conn, "migrations/0004_phase18_2_public_function_hardening.sql")
        _exec_sql_file(conn, "migrations/0005_phase18_2_atlas_and_public_rls.sql")

        # Set passwords on login roles for direct connection testing
        conn.execute("ALTER ROLE nexus_api_login WITH PASSWORD 'api_test_pw';")
        conn.execute("ALTER ROLE nexus_worker_login WITH PASSWORD 'worker_test_pw';")

        # 3. Verify separate API and Worker login role memberships & NOBYPASSRLS
        role_rows = conn.execute(
            """
            SELECT r.rolname, r.rolcanlogin, r.rolsuper, r.rolbypassrls,
                   ARRAY(
                       SELECT m_role.rolname
                       FROM pg_auth_members am
                       JOIN pg_roles m_role ON m_role.oid = am.roleid
                       WHERE am.member = r.oid
                       ORDER BY m_role.rolname
                   ) AS member_of
            FROM pg_roles r
            WHERE r.rolname IN (
                'nexus_api_login', 'nexus_worker_login', 'nexus_api_role', 'nexus_worker_role'
            )
            ORDER BY r.rolname
            """
        ).fetchall()
        role_map = {row[0]: row for row in role_rows}
        assert role_map["nexus_api_login"][1] is True
        assert role_map["nexus_api_login"][2] is False
        assert role_map["nexus_api_login"][3] is False
        assert role_map["nexus_api_login"][4] == ["nexus_api_role"]

        assert role_map["nexus_worker_login"][1] is True
        assert role_map["nexus_worker_login"][2] is False
        assert role_map["nexus_worker_login"][3] is False
        assert role_map["nexus_worker_login"][4] == ["nexus_worker_role"]

        # 4. Verify 0004 function privilege hardening
        privs = conn.execute(
            """
            SELECT
                has_function_privilege(
                    'anon', 'public.handle_rag_document_updated_at()', 'EXECUTE'
                ),
                has_function_privilege(
                    'anon', 'public.normalize_canonical_customer_id(text)', 'EXECUTE'
                ),
                has_function_privilege(
                    'anon', 'public.current_authenticated_customer_id()', 'EXECUTE'
                ),
                has_function_privilege(
                    'authenticated', 'public.normalize_canonical_customer_id(text)', 'EXECUTE'
                ),
                has_function_privilege(
                    'authenticated', 'public.current_authenticated_customer_id()', 'EXECUTE'
                )
            """
        ).fetchone()
        assert privs == (False, False, False, True, True)

        # Verify rag_documents BEFORE UPDATE trigger still fires for authenticated
        before_ts = conn.execute(
            "SELECT updated_at FROM public.rag_documents LIMIT 1"
        ).fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE authenticated")
            conn.execute("UPDATE public.rag_documents SET title = 'Updated Doc'")
        after_ts = conn.execute(
            "SELECT updated_at FROM public.rag_documents LIMIT 1"
        ).fetchone()[0]
        assert after_ts > before_ts

    # 5. Test nexus_api_login runtime behavior
    api_dsn = f"postgresql://nexus_api_login:api_test_pw@127.0.0.1:{port}/postgres"
    risk_uid = str(uuid.uuid4())
    ba_actor_uid = str(uuid.uuid4())
    ba_task_id = str(uuid.uuid4())
    with psycopg.connect(api_dsn) as api_conn:
        # 5a. risk_analyst is denied in agent_system.agent_tasks
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_role', 'risk_analyst', true)")
            api_conn.execute("SELECT set_config('nexus.actor_scope', 'risk', true)")
            api_conn.execute("SELECT set_config('nexus.actor_user_id', %s, true)", (risk_uid,))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                api_conn.execute(
                    """
                    INSERT INTO agent_system.agent_tasks (
                        task_id, owner_user_id, owner_role, query, payload_fingerprint, status
                    )
                    VALUES (%s, %s, 'risk_analyst', 'fraud check', 'fp-risk', 'pending')
                    """,
                    (str(uuid.uuid4()), risk_uid),
                )

        # 5b. business_analyst can insert/read own agent_tasks
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_role', 'business_analyst', true)")
            api_conn.execute("SELECT set_config('nexus.actor_scope', 'business', true)")
            api_conn.execute("SELECT set_config('nexus.actor_user_id', %s, true)", (ba_actor_uid,))
            api_conn.execute(
                """
                INSERT INTO agent_system.agent_tasks (
                    task_id, owner_user_id, owner_role, query, payload_fingerprint, status
                )
                VALUES (%s, %s, 'business_analyst', 'merchant bi', 'fp-ba', 'pending')
                """,
                (ba_task_id, ba_actor_uid),
            )
            rows = api_conn.execute("SELECT task_id::text FROM agent_system.agent_tasks").fetchall()
            assert rows == [(ba_task_id,)]

        # 5c. Phase 16 matrix on 5 public financial tables
        # admin: SELECT all 5
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_role', 'admin', true)")
            assert len(api_conn.execute("SELECT customer_id FROM public.customers").fetchall()) == 8
            assert len(api_conn.execute("SELECT account_id FROM public.accounts").fetchall()) == 8
            assert (
                len(api_conn.execute("SELECT transaction_id FROM public.transactions").fetchall())
                == 3
            )
            assert len(api_conn.execute("SELECT alert_id FROM public.fraud_alerts").fetchall()) == 1
            assert len(api_conn.execute("SELECT merchant_id FROM public.merchants").fetchall()) == 2
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                api_conn.execute("DELETE FROM public.merchants WHERE merchant_id = 'M001'")

        # business_analyst: merchants only
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_role', 'business_analyst', true)")
            assert len(api_conn.execute("SELECT merchant_id FROM public.merchants").fetchall()) == 2
            assert api_conn.execute("SELECT customer_id FROM public.customers").fetchall() == []
            assert api_conn.execute("SELECT account_id FROM public.accounts").fetchall() == []
            assert (
                api_conn.execute("SELECT transaction_id FROM public.transactions").fetchall() == []
            )
            assert api_conn.execute("SELECT alert_id FROM public.fraud_alerts").fetchall() == []

        # risk_analyst, customer, unassigned: denied all 5
        for denied_role in ("risk_analyst", "customer", "unassigned"):
            with api_conn.transaction():
                api_conn.execute("SELECT set_config('nexus.actor_role', %s, true)", (denied_role,))
                assert api_conn.execute("SELECT merchant_id FROM public.merchants").fetchall() == []
                assert api_conn.execute("SELECT customer_id FROM public.customers").fetchall() == []
                assert api_conn.execute("SELECT account_id FROM public.accounts").fetchall() == []
                assert (
                    api_conn.execute("SELECT transaction_id FROM public.transactions").fetchall()
                    == []
                )
                assert api_conn.execute("SELECT alert_id FROM public.fraud_alerts").fetchall() == []

        # 5d. ATLAS gateway functions: gw_get_merchant_analytics & gw_get_customer_segments
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_user_id', %s, true)", (ba_actor_uid,))
            api_conn.execute("SELECT set_config('nexus.actor_role', 'business_analyst', true)")
            m_rows = api_conn.execute(
                "SELECT merchant_id, merchant_name, category, total_volume, tx_count "
                "FROM agent_system.gw_get_merchant_analytics(NULL, NULL, NULL, NULL, 50)"
            ).fetchall()
            assert len(m_rows) == 2
            assert m_rows[0][0] == "M002"  # 10000.00 > 4000.00

            seg_rows = api_conn.execute(
                "SELECT segment_name, customer_count, avg_spend "
                "FROM agent_system.gw_get_customer_segments(NULL, NULL, NULL, 5)"
            ).fetchall()
            # 'vip' has 2 customers (< 5), so only 'retail' (6 customers) is returned
            assert len(seg_rows) == 1
            assert seg_rows[0][0] == "retail"
            assert seg_rows[0][1] == 6

            # Reject k-anonymity < 5 or > 1000
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_user_id', %s, true)", (ba_actor_uid,))
            api_conn.execute("SELECT set_config('nexus.actor_role', 'business_analyst', true)")
            with pytest.raises(psycopg.errors.RaiseException):
                api_conn.execute(
                    "SELECT * FROM agent_system.gw_get_customer_segments(NULL, NULL, NULL, 4)"
                )
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_user_id', %s, true)", (ba_actor_uid,))
            api_conn.execute("SELECT set_config('nexus.actor_role', 'business_analyst', true)")
            with pytest.raises(psycopg.errors.RaiseException):
                api_conn.execute(
                    "SELECT * FROM agent_system.gw_get_customer_segments(NULL, NULL, NULL, 1001)"
                )

            # Reject invalid limit and inverted date range
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_user_id', %s, true)", (ba_actor_uid,))
            api_conn.execute("SELECT set_config('nexus.actor_role', 'business_analyst', true)")
            with pytest.raises(psycopg.errors.RaiseException):
                api_conn.execute(
                    "SELECT * FROM agent_system.gw_get_merchant_analytics("
                    "NULL, NULL, NULL, NULL, 201)"
                )
        with api_conn.transaction():
            api_conn.execute("SELECT set_config('nexus.actor_user_id', %s, true)", (ba_actor_uid,))
            api_conn.execute("SELECT set_config('nexus.actor_role', 'business_analyst', true)")
            with pytest.raises(psycopg.errors.RaiseException):
                api_conn.execute(
                    "SELECT * FROM agent_system.gw_get_merchant_analytics(NULL, NULL, %s, %s, 50)",
                    (date(2026, 2, 1), date(2026, 1, 1)),
                )

        # Denied roles cannot call ATLAS gateway functions
        for denied_role in ("risk_analyst", "customer", "unassigned"):
            with api_conn.transaction():
                api_conn.execute(
                    "SELECT set_config('nexus.actor_user_id', %s, true)", (ba_actor_uid,)
                )
                api_conn.execute("SELECT set_config('nexus.actor_role', %s, true)", (denied_role,))
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    api_conn.execute(
                        "SELECT * FROM agent_system.gw_get_merchant_analytics("
                        "NULL, NULL, NULL, NULL, 50)"
                    )
            with api_conn.transaction():
                api_conn.execute(
                    "SELECT set_config('nexus.actor_user_id', %s, true)", (ba_actor_uid,)
                )
                api_conn.execute("SELECT set_config('nexus.actor_role', %s, true)", (denied_role,))
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    api_conn.execute(
                        "SELECT * FROM agent_system.gw_get_customer_segments(NULL, NULL, NULL, 5)"
                    )

    # 6. Test nexus_worker_login
    worker_dsn = f"postgresql://nexus_worker_login:worker_test_pw@127.0.0.1:{port}/postgres"
    with psycopg.connect(worker_dsn) as worker_conn, worker_conn.transaction():
        worker_conn.execute("SELECT set_config('nexus.is_worker', 'true', true)")
        rows = worker_conn.execute("SELECT task_id::text FROM agent_system.agent_tasks").fetchall()
        assert rows == [(ba_task_id,)]

    # 7. Clean rollback without CASCADE
    with psycopg.connect(dsn, autocommit=True) as conn:
        _exec_sql_file(conn, "scripts/db/rollback_phase18_2_public_policies.sql")
        _exec_sql_file(conn, "scripts/db/rollback_agent_system.sql")
        _exec_sql_file(conn, "scripts/db/rollback_nexus_roles.sql")
        _exec_sql_file(conn, "PHASE16_RLS_ROLLBACK_DRAFT.sql")

        schema_exists = conn.execute(
            "SELECT EXISTS ("
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = 'agent_system'"
            ")"
        ).fetchone()[0]
        assert schema_exists is False

        remaining_roles = conn.execute(
            "SELECT rolname FROM pg_roles WHERE rolname LIKE 'nexus_%'"
        ).fetchall()
        assert remaining_roles == []

        # Existing public tables preserved
        assert conn.execute("SELECT COUNT(*) FROM public.profiles").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM public.rag_documents").fetchone()[0] == 1
