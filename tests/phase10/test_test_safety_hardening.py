"""Regression tests for hardened test database isolation (Task 1)."""

import pytest
from src.data_access.test_safety import (
    TestEnvironmentSafetyError,
    extract_supabase_project_ref,
    validate_isolated_test_target,
)


def test_rejects_same_application_and_test_dsn() -> None:
    app_dsn = "postgresql://postgres.proj1:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
    with pytest.raises(TestEnvironmentSafetyError, match="same Supabase project|must not match"):
        validate_isolated_test_target(
            dsn=app_dsn,
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("other.supabase.co",),
            allowed_hosts=("aws-0-ap-south-1.pooler.supabase.com",),
            app_dsn=app_dsn,
        )


def test_extracts_project_refs_from_direct_and_pooler_dsns() -> None:
    assert (
        extract_supabase_project_ref(
            "postgresql://postgres:pw@db.directproj1234.supabase.co:5432/postgres"
        )
        == "directproj1234"
    )
    assert (
        extract_supabase_project_ref(
            "postgresql://postgres.poolerproj1234:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
        )
        == "poolerproj1234"
    )


def test_rejects_empty_allowed_hosts_for_remote_target() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="NEXUS_TEST_ALLOWED_HOSTS"):
        validate_isolated_test_target(
            dsn="postgresql://u:p@db.remotetest123.supabase.co:6543/postgres",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("db.finsightprod1.supabase.co",),
            allowed_hosts=(),
        )


def test_rejects_empty_blocked_hosts_for_remote_target() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="NEXUS_BLOCKED_PROD_HOSTS"):
        validate_isolated_test_target(
            dsn="postgresql://u:p@db.remotetest123.supabase.co:6543/postgres",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=(),
            allowed_hosts=("db.remotetest123.supabase.co",),
        )


def test_rejects_finsight_supabase_pooler_host_when_unapproved() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="allowlist"):
        validate_isolated_test_target(
            dsn="postgresql://postgres.abc1234:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("other-prod.supabase.co",),
            allowed_hosts=("isolated-staging.supabase.co",),
        )


def test_rejects_unapproved_remote_host() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="allowlist"):
        validate_isolated_test_target(
            dsn="postgresql://u:p@rogue-db.example.com:5432/postgres",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("finsight.supabase.co",),
            allowed_hosts=("approved-test.supabase.co",),
        )


def test_accepts_approved_isolated_remote_test_host() -> None:
    schema = validate_isolated_test_target(
        dsn="postgresql://postgres.testproj1234:pw@db.testproj1234.supabase.co:6543/postgres",
        schema="agent_system_test",
        environment="development",
        allow_destructive_cleanup=True,
        blocked_hosts=("aws-0-ap-south-1.pooler.supabase.com",),
        allowed_hosts=("db.testproj1234.supabase.co",),
        allowed_db_names=("postgres",),
        app_dsn="postgresql://postgres.finsight1234:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
    )
    assert schema == "agent_system_test"


def test_preserves_localhost_testing_safely() -> None:
    schema = validate_isolated_test_target(
        dsn="postgresql://postgres:postgres@localhost:5432/nexus_test",
        schema="agent_system_test",
        environment="development",
        allow_destructive_cleanup=True,
        app_dsn="postgresql://postgres:postgres@localhost:5432/finsight_dev",
    )
    assert schema == "agent_system_test"


def test_rejects_non_test_schema_name() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="dedicated 'agent_system_test'"):
        validate_isolated_test_target(
            dsn="postgresql://postgres:postgres@localhost:5432/nexus_test",
            schema="scratch",
            environment="development",
            allow_destructive_cleanup=True,
        )


def test_accepts_suffixed_isolated_test_schema_name() -> None:
    schema = validate_isolated_test_target(
        dsn="postgresql://postgres:postgres@localhost:5432/nexus_test",
        schema="agent_system_test_worker1",
        environment="development",
        allow_destructive_cleanup=True,
    )
    assert schema == "agent_system_test_worker1"


@pytest.mark.parametrize(
    "query_option",
    (
        "host=unapproved.example",
        "hostaddr=203.0.113.9",
        "port=6543",
        "dbname=production",
        "service=production",
        "servicefile=%2Ftmp%2Fpg_service.conf",
        "user=other_user",
        "target_session_attrs=read-write",
        "load_balance_hosts=leastconn",
    ),
)
def test_rejects_connection_target_overrides_in_dsn_query(query_option: str) -> None:
    dsn = f"postgresql://test:pw@approved.example:5432/nexus_test?{query_option}"
    with pytest.raises(TestEnvironmentSafetyError, match="override its connection target"):
        validate_isolated_test_target(
            dsn=dsn,
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("production.example",),
            allowed_hosts=("approved.example",),
            allowed_db_names=("nexus_test",),
        )


@pytest.mark.parametrize(
    "option_name",
    ("PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGSERVICE", "PGSERVICEFILE"),
)
def test_rejects_postgres_target_override_environment(
    option_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGSERVICE", "PGSERVICEFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(option_name, "configured-target")

    with pytest.raises(TestEnvironmentSafetyError, match="target override environment"):
        validate_isolated_test_target(
            dsn="postgresql://test:pw@localhost:5432/nexus_test",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
        )


def test_rejects_same_database_with_different_users_and_loopback_aliases() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="must not match"):
        validate_isolated_test_target(
            dsn="postgresql://test_user:pw@127.0.0.1:5432/nexus_test",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            app_dsn="postgresql://app_user:pw@localhost:5432/nexus_test",
        )


def test_requires_process_application_dsn_for_destructive_tests() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="DATABASE_URL must be present"):
        validate_isolated_test_target(
            dsn="postgresql://test:pw@localhost:5432/nexus_test",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            require_app_dsn=True,
        )


def test_rejects_production_labeled_dsn_and_missing_cleanup_opt_in() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="production-labeled"):
        validate_isolated_test_target(
            dsn="postgresql://u:p@localhost:5432/finsight_production",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
        )
    with pytest.raises(TestEnvironmentSafetyError, match="allow_destructive_cleanup"):
        validate_isolated_test_target(
            dsn="postgresql://u:p@localhost:5432/nexus_test",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=False,
        )


def test_rejects_direct_vs_pooler_same_supabase_project_even_if_allowlisted() -> None:
    app_pooler = (
        "postgresql://postgres.sharedproj1234:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
    )
    test_direct = "postgresql://postgres:pw@db.sharedproj1234.supabase.co:5432/postgres"
    with pytest.raises(TestEnvironmentSafetyError, match="same Supabase project"):
        validate_isolated_test_target(
            dsn=test_direct,
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("aws-0-ap-south-1.pooler.supabase.com",),
            allowed_hosts=("db.sharedproj1234.supabase.co",),
            app_dsn=app_pooler,
        )


def test_rejects_session_vs_transaction_pooler_same_project_ref() -> None:
    app_tx = (
        "postgresql://postgres.sharedproj1234:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
    )
    test_session = (
        "postgresql://nexus_test.sharedproj1234:pw@aws-0-us-east-1.pooler.supabase.com:5432/postgres"
    )
    with pytest.raises(TestEnvironmentSafetyError, match="same Supabase project"):
        validate_isolated_test_target(
            dsn=test_session,
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("aws-0-ap-south-1.pooler.supabase.com",),
            allowed_hosts=("aws-0-us-east-1.pooler.supabase.com",),
            app_dsn=app_tx,
        )


def test_accepts_different_supabase_project_refs() -> None:
    app_pooler = (
        "postgresql://postgres.finsightproj12:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
    )
    test_pooler = (
        "postgresql://postgres.isotestproj34:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
    )
    schema = validate_isolated_test_target(
        dsn=test_pooler,
        schema="agent_system_test",
        environment="development",
        allow_destructive_cleanup=True,
        blocked_hosts=("db.finsightproj12.supabase.co",),
        allowed_hosts=("aws-0-ap-south-1.pooler.supabase.com",),
        app_dsn=app_pooler,
    )
    assert schema == "agent_system_test"


def test_rejects_missing_project_ref_and_malformed_supabase_dsns() -> None:
    with pytest.raises(TestEnvironmentSafetyError, match="missing valid project reference"):
        validate_isolated_test_target(
            dsn="postgresql://postgres:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("other.supabase.co",),
            allowed_hosts=("aws-0-ap-south-1.pooler.supabase.com",),
        )
    with pytest.raises(TestEnvironmentSafetyError, match="scheme|hostname"):
        validate_isolated_test_target(
            dsn="not-a-valid-dsn",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
        )
    for malformed_dsn in (
        "postgresql://postgres:pw@db.testproj1234.supabase.co:not-a-port/postgres",
        "postgresql://postgres:pw@[not-a-valid-host/postgres",
    ):
        with pytest.raises(TestEnvironmentSafetyError, match="malformed"):
            validate_isolated_test_target(
                dsn=malformed_dsn,
                schema="agent_system_test",
                environment="development",
                allow_destructive_cleanup=True,
                blocked_hosts=("other.supabase.co",),
                allowed_hosts=("db.testproj1234.supabase.co",),
            )
    with pytest.raises(TestEnvironmentSafetyError, match="Application DATABASE_URL.*malformed"):
        validate_isolated_test_target(
            dsn="postgresql://postgres.testproj1234:pw@db.testproj1234.supabase.co:5432/postgres",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("other.supabase.co",),
            allowed_hosts=("db.testproj1234.supabase.co",),
            app_dsn="postgresql://postgres:pw@[not-a-valid-host/postgres",
        )
    with pytest.raises(TestEnvironmentSafetyError, match="explicitly blocked"):
        validate_isolated_test_target(
            dsn="postgresql://postgres:pw@db.blockedproj123.supabase.co:5432/postgres",
            schema="agent_system_test",
            environment="development",
            allow_destructive_cleanup=True,
            blocked_hosts=("other.supabase.co",),
            allowed_hosts=("db.blockedproj123.supabase.co",),
            blocked_project_refs=("blockedproj123",),
        )
