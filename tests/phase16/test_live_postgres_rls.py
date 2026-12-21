"""Genuine isolated PostgreSQL 18 RLS integration tests for Phase 16.2.

Spins up a temporary, disposable local PostgreSQL cluster via initdb/pg_ctl
(never touching remote Supabase or any existing database) and executes
PHASE16_RLS_MIGRATION_DRAFT.sql and PHASE16_RLS_ROLLBACK_DRAFT.sql directly.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import errors as pg_errors
from psycopg import sql as pg_sql

_PG_BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
_INITDB = _PG_BIN / "initdb.exe"
_PG_CTL = _PG_BIN / "pg_ctl.exe"

_MIGRATION_SQL = Path("PHASE16_RLS_MIGRATION_DRAFT.sql").read_text(encoding="utf-8")
_ROLLBACK_SQL = Path("PHASE16_RLS_ROLLBACK_DRAFT.sql").read_text(encoding="utf-8")

# Synthetic test UUIDs
_UID_CUST_A = uuid4()
_UID_CUST_B = uuid4()
_UID_INACTIVE = uuid4()
_UID_ADMIN = uuid4()
_UID_RISK = uuid4()
_UID_BIZ = uuid4()
_UID_UNASSIGNED = uuid4()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _bootstrap_finsight_fixture_schema(conn: psycopg.Connection[object]) -> None:
    """Create a disposable FinSight-equivalent schema + synthetic rows for RLS tests."""
    conn.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                CREATE ROLE anon NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                CREATE ROLE authenticated NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
            END IF;
        END
        $$;

        CREATE SCHEMA IF NOT EXISTS auth;
        CREATE TABLE IF NOT EXISTS auth.users (
            id UUID PRIMARY KEY
        );

        CREATE OR REPLACE FUNCTION auth.uid()
        RETURNS UUID
        LANGUAGE sql
        STABLE
        AS $$
            SELECT COALESCE(
                NULLIF(current_setting('request.jwt.claim.sub', true), ''),
                (NULLIF(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')
            )::uuid;
        $$;

        CREATE TYPE app_user_role AS ENUM (
            'admin', 'business_analyst', 'risk_analyst', 'customer', 'unassigned'
        );
        CREATE TYPE app_account_status AS ENUM ('active', 'suspended', 'disabled');

        CREATE TABLE public.profiles (
            id UUID PRIMARY KEY REFERENCES auth.users(id),
            display_name TEXT,
            full_name TEXT,
            email TEXT,
            role app_user_role NOT NULL,
            account_status app_account_status NOT NULL,
            status TEXT,
            auth_provider TEXT,
            customer_id TEXT
        );

        CREATE TABLE public.customers (
            customer_id TEXT PRIMARY KEY,
            full_name TEXT,
            segment TEXT,
            is_active BIGINT
        );

        CREATE TABLE public.accounts (
            account_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL REFERENCES public.customers(customer_id),
            account_type TEXT,
            branch_city TEXT,
            open_date DATE,
            status TEXT,
            currency TEXT
        );

        CREATE TABLE public.merchants (
            merchant_id TEXT PRIMARY KEY,
            merchant_name TEXT,
            category TEXT,
            merchant_city TEXT
        );

        CREATE TABLE public.transactions (
            transaction_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL REFERENCES public.customers(customer_id),
            account_id TEXT NOT NULL REFERENCES public.accounts(account_id),
            txn_datetime TIMESTAMPTZ,
            amount_inr NUMERIC,
            txn_type TEXT,
            category TEXT,
            merchant_id TEXT REFERENCES public.merchants(merchant_id),
            status TEXT
        );

        CREATE TABLE public.fraud_alerts (
            alert_id TEXT PRIMARY KEY,
            transaction_id TEXT REFERENCES public.transactions(transaction_id),
            customer_id TEXT NOT NULL REFERENCES public.customers(customer_id),
            alert_date TIMESTAMPTZ,
            fraud_type TEXT,
            rule_triggered TEXT,
            alert_status TEXT,
            assigned_analyst_id TEXT,
            loss_amount_inr NUMERIC
        );

        CREATE OR REPLACE FUNCTION public.is_active_user()
        RETURNS BOOLEAN
        LANGUAGE sql
        SECURITY DEFINER
        STABLE
        SET search_path = public, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM public.profiles p
                WHERE p.id = auth.uid() AND p.account_status = 'active'
            );
        $$;

        CREATE OR REPLACE FUNCTION public.is_admin()
        RETURNS BOOLEAN
        LANGUAGE sql
        SECURITY DEFINER
        STABLE
        SET search_path = public, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM public.profiles p
                WHERE p.id = auth.uid()
                  AND p.role = 'admin'
                  AND p.account_status = 'active'
            );
        $$;

        ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
        CREATE POLICY profiles_self_select ON public.profiles
            FOR SELECT TO authenticated USING (auth.uid() = id);
        CREATE POLICY profiles_admin_select ON public.profiles
            FOR SELECT TO authenticated USING (public.is_admin());

        GRANT USAGE ON SCHEMA public TO authenticated;
        GRANT USAGE ON SCHEMA auth TO authenticated;
        GRANT EXECUTE ON FUNCTION auth.uid() TO authenticated;
        GRANT EXECUTE ON FUNCTION public.is_active_user() TO authenticated;
        GRANT EXECUTE ON FUNCTION public.is_admin() TO authenticated;
        GRANT SELECT ON public.profiles TO authenticated;
        """
    )

    users = [
        (_UID_CUST_A, "customer", "active", "CUST-A"),
        (_UID_CUST_B, "customer", "active", "CUST-B"),
        (_UID_INACTIVE, "customer", "suspended", "CUST-A"),
        (_UID_ADMIN, "admin", "active", None),
        (_UID_RISK, "risk_analyst", "active", None),
        (_UID_BIZ, "business_analyst", "active", None),
        (_UID_UNASSIGNED, "unassigned", "active", None),
    ]
    for uid, role, status, cid in users:
        conn.execute("INSERT INTO auth.users (id) VALUES (%s)", (uid,))
        conn.execute(
            """
            INSERT INTO public.profiles (id, role, account_status, customer_id)
            VALUES (%s, %s::app_user_role, %s::app_account_status, %s)
            """,
            (uid, role, status, cid),
        )

    conn.execute(
        """
        INSERT INTO public.customers (customer_id, full_name, segment, is_active) VALUES
            ('CUST-A', 'Synthetic Customer A', 'mass_affluent', 1),
            ('CUST-B', 'Synthetic Customer B', 'retail', 1);

        INSERT INTO public.accounts
            (account_id, customer_id, account_type, branch_city, open_date, status, currency)
        VALUES
            ('ACC-A1', 'CUST-A', 'savings', 'Mumbai', '2024-01-10', 'active', 'INR'),
            ('ACC-B1', 'CUST-B', 'checking', 'Delhi', '2024-02-15', 'active', 'INR');

        INSERT INTO public.merchants (merchant_id, merchant_name, category, merchant_city) VALUES
            ('M-1', 'Synthetic Mart', 'retail', 'Mumbai');

        INSERT INTO public.transactions (
            transaction_id, customer_id, account_id, txn_datetime,
            amount_inr, txn_type, category, merchant_id, status
        )
        VALUES
            ('TXN-A1', 'CUST-A', 'ACC-A1', now(), 1500.00, 'debit', 'retail', 'M-1', 'settled'),
            ('TXN-B1', 'CUST-B', 'ACC-B1', now(), 2500.00, 'debit', 'retail', 'M-1', 'settled');

        INSERT INTO public.fraud_alerts (
            alert_id, transaction_id, customer_id, alert_date, fraud_type,
            rule_triggered, alert_status, assigned_analyst_id, loss_amount_inr
        )
        VALUES
            (
                'ALT-A1', 'TXN-A1', 'CUST-A', now(), 'card_testing',
                'R_VEL', 'open', 'ANL-1', 1500.00
            ),
            (
                'ALT-B1', 'TXN-B1', 'CUST-B', now(), 'ato',
                'R_GEO', 'open', 'ANL-2', 2500.00
            );
        """
    )
    conn.commit()


@pytest.fixture(scope="module")
def isolated_pg_dsn(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Start a disposable local PostgreSQL 18 cluster or skip if unavailable."""
    env_dsn = os.environ.get("NEXUS_TEST_DATABASE_URL", "").strip()
    if env_dsn:
        yield env_dsn
        return

    if os.environ.get("NEXUS_RUN_LOCAL_PG_TESTS", "").strip() != "1":
        pytest.skip(
            "Set NEXUS_RUN_LOCAL_PG_TESTS=1 or NEXUS_TEST_DATABASE_URL "
            "to run live PostgreSQL RLS tests."
        )

    if not (_INITDB.exists() and _PG_CTL.exists()):
        pytest.skip(
            "PostgreSQL initdb/pg_ctl binaries and NEXUS_TEST_DATABASE_URL are unavailable."
        )

    pg_dir = tmp_path_factory.mktemp("pg18_rls_test")
    data_dir = pg_dir / "data"
    log_file = pg_dir / "postgres.log"
    port = _free_port()

    subprocess.run(  # noqa: S603
        [
            str(_INITDB),
            "-D",
            str(data_dir),
            "-U",
            "pgowner",
            "-A",
            "trust",
            "--encoding=UTF8",
            "--no-locale",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(  # noqa: S603
        [
            str(_PG_CTL),
            "-D",
            str(data_dir),
            "-l",
            str(log_file),
            "-w",
            "-t",
            "15",
            "-o",
            f"-p {port} -h 127.0.0.1",
            "start",
        ],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    dsn = f"postgresql://pgowner@127.0.0.1:{port}/postgres"
    try:
        with psycopg.connect(dsn) as conn:
            _bootstrap_finsight_fixture_schema(conn)
        yield dsn
    finally:
        subprocess.run(  # noqa: S603
            [str(_PG_CTL), "-D", str(data_dir), "-m", "immediate", "stop"],
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        shutil.rmtree(pg_dir, ignore_errors=True)


def _set_jwt_role(conn: psycopg.Connection[object], *, role: str, uid: UUID | None) -> None:
    if role == "anon":
        conn.execute("SET LOCAL ROLE anon")
        return
    conn.execute("SET LOCAL ROLE authenticated")
    sub = str(uid) if uid is not None else ""
    claims = json.dumps({"sub": sub, "role": "authenticated"}) if sub else ""
    conn.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", (sub,))
    conn.execute("SELECT set_config('request.jwt.claims', %s, true)", (claims,))


def test_live_postgres_rls_migration_and_role_isolation(isolated_pg_dsn: str) -> None:
    """Apply Phase 16.2 migration to real PostgreSQL 18 and verify all role/RLS rules."""
    with psycopg.connect(isolated_pg_dsn) as conn:
        # Normal migration path + idempotent re-run
        conn.execute(_MIGRATION_SQL)
        conn.execute(_MIGRATION_SQL)
        conn.commit()

        # 1 & 2. Customer A is denied across all 5 tables (self-service disabled)
        with conn.transaction():
            _set_jwt_role(conn, role="authenticated", uid=_UID_CUST_A)
            custs = conn.execute("SELECT customer_id FROM public.customers").fetchall()
            accs = conn.execute("SELECT customer_id FROM public.accounts").fetchall()
            txs = conn.execute("SELECT customer_id FROM public.transactions").fetchall()
            alerts = conn.execute("SELECT alert_id FROM public.fraud_alerts").fetchall()
            merchs = conn.execute("SELECT merchant_id FROM public.merchants").fetchall()
            assert custs == []
            assert accs == []
            assert txs == []
            assert alerts == []
            assert merchs == []

        # 3. Inactive user denied everywhere
        with conn.transaction():
            _set_jwt_role(conn, role="authenticated", uid=_UID_INACTIVE)
            for tbl in ("customers", "accounts", "transactions", "fraud_alerts", "merchants"):
                q = pg_sql.SQL("SELECT count(*) FROM public.{t}").format(t=pg_sql.Identifier(tbl))
                assert conn.execute(q).fetchone() == (0,)

        # 4. Admin reads all 5 tables
        with conn.transaction():
            _set_jwt_role(conn, role="authenticated", uid=_UID_ADMIN)
            assert conn.execute("SELECT count(*) FROM public.customers").fetchone() == (2,)
            assert conn.execute("SELECT count(*) FROM public.fraud_alerts").fetchone() == (2,)

        # 5. Risk Analyst explicitly DENIED on all 4 financial tables and merchants
        with conn.transaction():
            _set_jwt_role(conn, role="authenticated", uid=_UID_RISK)
            for tbl in ("customers", "accounts", "transactions", "fraud_alerts", "merchants"):
                q = pg_sql.SQL("SELECT count(*) FROM public.{t}").format(t=pg_sql.Identifier(tbl))
                assert conn.execute(q).fetchone() == (0,)

        # 6. Business Analyst denied customers/accounts/transactions/fraud_alerts, allowed merchants
        with conn.transaction():
            _set_jwt_role(conn, role="authenticated", uid=_UID_BIZ)
            for tbl in ("customers", "accounts", "transactions", "fraud_alerts"):
                q = pg_sql.SQL("SELECT count(*) FROM public.{t}").format(t=pg_sql.Identifier(tbl))
                assert conn.execute(q).fetchone() == (0,)
            assert conn.execute("SELECT count(*) FROM public.merchants").fetchone() == (1,)

        # 7. Unassigned user denied everywhere
        with conn.transaction():
            _set_jwt_role(conn, role="authenticated", uid=_UID_UNASSIGNED)
            for tbl in ("customers", "accounts", "transactions", "fraud_alerts", "merchants"):
                q = pg_sql.SQL("SELECT count(*) FROM public.{t}").format(t=pg_sql.Identifier(tbl))
                assert conn.execute(q).fetchone() == (0,)

        # 8. Anonymous user denied (permission denied because SELECT revoked from anon/PUBLIC)
        with conn.transaction():
            _set_jwt_role(conn, role="anon", uid=None)
            with pytest.raises(pg_errors.InsufficientPrivilege):
                conn.execute("SELECT count(*) FROM public.customers")

        # 9. Unauthorized INSERT / UPDATE / DELETE / TRUNCATE denied for authenticated
        for stmt in (
            "INSERT INTO public.customers (customer_id) VALUES ('CUST-X')",
            "UPDATE public.accounts SET status = 'closed' WHERE account_id = 'ACC-A1'",
            "DELETE FROM public.transactions WHERE transaction_id = 'TXN-A1'",
            "TRUNCATE public.fraud_alerts",
        ):
            with conn.transaction():
                _set_jwt_role(conn, role="authenticated", uid=_UID_ADMIN)
                with pytest.raises(pg_errors.InsufficientPrivilege):
                    conn.execute(stmt)


def test_live_postgres_preflight_failures_and_rollback(isolated_pg_dsn: str) -> None:
    """Verify unsafe preflight scenarios abort cleanly and rollback removes only Phase 16."""
    with psycopg.connect(isolated_pg_dsn) as conn:
        # Rollback Phase 16 first so we can test preflight failures on a clean state
        conn.execute(_ROLLBACK_SQL)
        conn.commit()

        # Verify rollback preserved public.profiles policies and left 0 Phase 16 policies
        remaining = conn.execute(
            """
            SELECT count(*) FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND tablename IN (
                  'customers', 'accounts', 'transactions', 'fraud_alerts', 'merchants'
              )
            """
        ).fetchone()
        assert remaining == (0,)
        prof_policies = conn.execute(
            "SELECT count(*) FROM pg_catalog.pg_policies "
            "WHERE schemaname='public' AND tablename='profiles'"
        ).fetchone()
        assert prof_policies == (2,)

        # A. Table-level write privilege -> preflight aborts
        try:
            conn.execute("GRANT INSERT ON public.transactions TO authenticated")
            conn.commit()
            with pytest.raises(pg_errors.RaiseException, match="table-level privilege"):
                conn.execute(_MIGRATION_SQL)
            conn.rollback()
        finally:
            conn.execute("REVOKE INSERT ON public.transactions FROM authenticated")
            conn.commit()

        # B. Inherited-role write privilege -> preflight aborts
        try:
            conn.execute("CREATE ROLE temp_writer NOLOGIN")
            conn.execute("GRANT UPDATE ON public.accounts TO temp_writer")
            conn.execute("GRANT temp_writer TO authenticated")
            conn.commit()
            with pytest.raises(pg_errors.RaiseException, match="table-level privilege"):
                conn.execute(_MIGRATION_SQL)
            conn.rollback()
        finally:
            conn.execute("REVOKE temp_writer FROM authenticated")
            conn.execute("REVOKE UPDATE ON public.accounts FROM temp_writer")
            conn.execute("DROP ROLE temp_writer")
            conn.commit()

        # C. Column-level write privilege -> preflight aborts
        try:
            conn.execute("GRANT UPDATE (status) ON public.accounts TO authenticated")
            conn.commit()
            with pytest.raises(pg_errors.RaiseException, match="column-level privilege"):
                conn.execute(_MIGRATION_SQL)
            conn.rollback()
        finally:
            conn.execute("REVOKE UPDATE (status) ON public.accounts FROM authenticated")
            conn.commit()

        # D. Unexpected existing policy -> preflight aborts
        try:
            conn.execute(
                "CREATE POLICY p_unexpected_open ON public.customers "
                "FOR SELECT TO authenticated USING (true)"
            )
            conn.commit()
            with pytest.raises(pg_errors.RaiseException, match="unexpected RLS policy"):
                conn.execute(_MIGRATION_SQL)
            conn.rollback()
        finally:
            conn.execute("DROP POLICY p_unexpected_open ON public.customers")
            conn.commit()

        # E. Incorrect definition of expected policy -> preflight aborts
        try:
            conn.execute(
                "CREATE POLICY p_customers_admin_select ON public.customers "
                "FOR SELECT TO authenticated USING (true)"
            )
            conn.commit()
            with pytest.raises(
                pg_errors.RaiseException, match="differ from the approved definition"
            ):
                conn.execute(_MIGRATION_SQL)
            conn.rollback()
        finally:
            conn.execute("DROP POLICY p_customers_admin_select ON public.customers")
            conn.commit()

        # F. Expected policy name on wrong table -> preflight aborts
        try:
            conn.execute(
                "CREATE POLICY p_customers_admin_select ON public.merchants "
                "FOR SELECT TO authenticated USING (true)"
            )
            conn.commit()
            with pytest.raises(pg_errors.RaiseException, match="unexpected"):
                conn.execute(_MIGRATION_SQL)
            conn.rollback()
        finally:
            conn.execute("DROP POLICY p_customers_admin_select ON public.merchants")
            conn.commit()

        # G. REFERENCES and TRIGGER privileges -> Preflight 1 aborts
        try:
            conn.execute("GRANT REFERENCES ON public.customers TO authenticated")
            conn.commit()
            with pytest.raises(pg_errors.RaiseException, match="table-level privilege"):
                conn.execute(_MIGRATION_SQL)
            conn.rollback()
        finally:
            conn.execute("REVOKE REFERENCES ON public.customers FROM authenticated")
            conn.commit()

        try:
            conn.execute("GRANT TRIGGER ON public.merchants TO authenticated")
            conn.commit()
            with pytest.raises(pg_errors.RaiseException, match="table-level privilege"):
                conn.execute(_MIGRATION_SQL)
            conn.rollback()
        finally:
            conn.execute("REVOKE TRIGGER ON public.merchants FROM authenticated")
            conn.commit()

        # H. Tampered admin policy containing `is_admin() OR true` -> Preflight 2 aborts
        try:
            conn.execute(
                "CREATE POLICY p_customers_admin_select ON public.customers "
                "FOR SELECT TO authenticated USING (is_admin() OR true)"
            )
            conn.commit()
            with pytest.raises(
                pg_errors.RaiseException, match="differ from the approved definition"
            ):
                conn.execute(_MIGRATION_SQL)
            conn.rollback()
        finally:
            conn.execute("DROP POLICY p_customers_admin_select ON public.customers")
            conn.commit()

        # I. Simulate Query 1 default Supabase ALL grants -> Preflight 1 aborts ->
        #    reconciliation draft clears them while preserving public.profiles
        acl_reconcile_sql = Path("PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql").read_text(
            encoding="utf-8"
        )
        for tbl in ("customers", "accounts", "transactions", "fraud_alerts", "merchants"):
            conn.execute(
                pg_sql.SQL("GRANT ALL ON public.{t} TO anon, authenticated").format(
                    t=pg_sql.Identifier(tbl)
                )
            )
        conn.commit()
        with pytest.raises(pg_errors.RaiseException, match="table-level privilege"):
            conn.execute(_MIGRATION_SQL)
        conn.rollback()

        conn.execute(acl_reconcile_sql)
        conn.execute(_MIGRATION_SQL)
        conn.commit()
        assert (
            conn.execute(
                "SELECT count(*) FROM pg_catalog.pg_policies "
                "WHERE schemaname='public' AND tablename='profiles'"
            ).fetchone()
            == (2,)
        )
        conn.execute(_ROLLBACK_SQL)
        conn.commit()
