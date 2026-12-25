"""Phase 29 local SQL invariant tests and staging PostgreSQL test templates."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from src.data_access.test_safety import TestEnvironmentSafetyError, validate_isolated_test_target

_MIGRATION_0009 = Path("migrations/0009_phase29_atlas_live_aggregate_gateway.sql")
_ROLLBACK_0009 = Path("migrations/rollback_0009_phase29_atlas_live_aggregate_gateway.sql")
_VERIFY_SQL = Path("phase29_atlas_verify.sql")


def test_migration_0009_security_and_dependency_invariants() -> None:
    sql_text = _MIGRATION_0009.read_text(encoding="utf-8")
    rb_text = _ROLLBACK_0009.read_text(encoding="utf-8")
    verify_text = _VERIFY_SQL.read_text(encoding="utf-8")

    # Transaction wrapping
    assert "BEGIN;" in sql_text
    assert "COMMIT;" in sql_text

    # Dependency preflight checks
    assert "current_actor_user_id()" in sql_text
    assert "current_actor_role()" in sql_text
    assert "current_actor_is_worker()" in sql_text
    assert "public.merchants" in sql_text
    assert "public.customers" in sql_text
    assert "public.transactions" in sql_text

    # Both functions must enforce SECURITY DEFINER, empty search_path, and role check
    fn_body = sql_text.split("-- 2. SECURITY DEFINER")[1].split("REVOKE ALL ON FUNCTION")[0]
    assert fn_body.count("SECURITY DEFINER") == 2
    assert fn_body.count("SET search_path = ''") == 2
    assert fn_body.count("v_actor_role NOT IN ('admin', 'business_analyst')") == 2
    assert "EXECUTE '" not in fn_body

    # k-anonymity >= 5, paired date check, 7-day window, atomic 30/hr budget, md5 audit
    assert "p_min_cohort_size < 5" in sql_text
    assert "(p_start_date IS NULL) <> (p_end_date IS NULL)" in sql_text
    assert "(p_end_date - p_start_date) < 6" in sql_text
    assert sql_text.count("ON CONFLICT (actor_user_id, window_bucket)") == 2
    assert sql_text.count("v_query_count > 30") == 2
    assert sql_text.count("md5(") == 2

    # RLS + FORCE RLS + revokes on budget & audit tables
    for tbl in ("agent_system.atlas_query_budgets", "agent_system.atlas_query_audit"):
        assert f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY" in sql_text
        assert f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY" in sql_text
        assert f"REVOKE ALL ON TABLE {tbl} FROM PUBLIC" in sql_text
        assert f"REVOKE ALL ON TABLE {tbl} FROM anon" in sql_text
        assert f"REVOKE ALL ON TABLE {tbl} FROM authenticated" in sql_text

    # Function revokes from PUBLIC, anon, authenticated and narrow EXECUTE grants
    for fn in (
        "agent_system.gw_get_merchant_analytics(TEXT, TEXT, DATE, DATE, INTEGER)",
        "agent_system.gw_get_customer_segments(TEXT, DATE, DATE, INTEGER)",
    ):
        assert f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC" in sql_text
        assert f"REVOKE ALL ON FUNCTION {fn} FROM anon" in sql_text
        assert f"REVOKE ALL ON FUNCTION {fn} FROM authenticated" in sql_text
        assert f"GRANT EXECUTE ON FUNCTION {fn} TO nexus_api_role" in sql_text
        assert f"GRANT EXECUTE ON FUNCTION {fn} TO nexus_worker_role" in sql_text

    # No direct public.* SELECT grants added in 0009
    assert "GRANT SELECT ON public." not in sql_text
    assert "GRANT SELECT ON TABLE public." not in sql_text

    # Rollback safety: drops only the 4 Phase 29 objects without CASCADE
    assert "CASCADE" not in rb_text.upper()
    assert "DROP FUNCTION IF EXISTS agent_system.gw_get_customer_segments" in rb_text
    assert "DROP FUNCTION IF EXISTS agent_system.gw_get_merchant_analytics" in rb_text
    assert "DROP TABLE IF EXISTS agent_system.atlas_query_audit" in rb_text
    assert "DROP TABLE IF EXISTS agent_system.atlas_query_budgets" in rb_text
    assert "agent_tasks" not in rb_text

    # Verification script covers ownership, search_path, EXECUTE, and FORCE RLS
    assert "prosecdef" in verify_text
    assert "proconfig" in verify_text
    assert "routine_privileges" in verify_text
    assert "relforcerowsecurity" in verify_text


@pytest.mark.skipif(
    not os.getenv("NEXUS_TEST_DATABASE_URL"),
    reason="Staging/isolated PostgreSQL test DSN (NEXUS_TEST_DATABASE_URL) not configured.",
)
def test_staging_atlas_gw_functions_placeholder() -> None:
    """Staging-only integration check (requires 0009 applied in isolated/staging DB)."""


def test_staging_target_safety_guards() -> None:
    """Verify isolated test/staging target guards reject production targets and unsafe schemas."""
    staging_dsn = "postgresql://nexus_test:secret@db.stagingref123.supabase.co:5432/postgres"
    prod_dsn = "postgresql://nexus_api:secret@db.prodref999.supabase.co:5432/postgres"

    with pytest.raises(TestEnvironmentSafetyError):
        validate_isolated_test_target(
            dsn=staging_dsn,
            schema="agent_system_test",
            environment="production",
            allow_destructive_cleanup=False,
            app_dsn=prod_dsn,
            require_app_dsn=True,
        )

    with pytest.raises(TestEnvironmentSafetyError):
        validate_isolated_test_target(
            dsn=staging_dsn,
            schema="agent_system",
            environment="staging",
            allow_destructive_cleanup=False,
            app_dsn=prod_dsn,
            require_app_dsn=True,
        )

    with pytest.raises(TestEnvironmentSafetyError):
        validate_isolated_test_target(
            dsn=prod_dsn,
            schema="agent_system_test",
            environment="staging",
            allow_destructive_cleanup=False,
            app_dsn=prod_dsn,
            require_app_dsn=True,
        )

    with pytest.raises(TestEnvironmentSafetyError):
        validate_isolated_test_target(
            dsn=staging_dsn,
            schema="agent_system_test",
            environment="staging",
            allow_destructive_cleanup=False,
            app_dsn=prod_dsn,
            blocked_project_refs=("stagingref123",),
            require_app_dsn=True,
        )

    preflight_text = Path("phase29_2_staging_preflight.sql").read_text(encoding="utf-8").upper()
    for forbidden_kw in (
        "INSERT ",
        "UPDATE ",
        "DELETE ",
        "DROP ",
        "ALTER ",
        "CREATE ",
        "GRANT ",
        "REVOKE ",
    ):
        assert forbidden_kw not in preflight_text
