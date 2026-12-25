"""Mandatory safety guards preventing destructive tests from touching production DBs."""

import ipaddress
import os
import re
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlparse

from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict

_SAFE_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_RESERVED_SYSTEM_SCHEMAS = frozenset(
    {
        "public",
        "auth",
        "storage",
        "realtime",
        "extensions",
        "pg_catalog",
        "information_schema",
        "pg_toast",
        "vault",
        "supabase_functions",
    }
)
_PROD_HOST_MARKERS = ("prod", "production", "live")
PRODUCTION_SUPABASE_PROJECT_REF = "ncfzjltffljconwihvpk"
_STAGING_PROJECT_REF_RE = re.compile(r"^[a-z0-9-]{4,63}$")
_LOCALHOST_HOSTS = frozenset({"localhost"})
_KNOWN_SHARED_FINSIGHT_HOSTS = frozenset({"aws-0-ap-south-1.pooler.supabase.com"})
_SUPABASE_DIRECT_HOST_RE = re.compile(r"^db\.([a-z0-9-]{4,63})\.supabase\.co$")
_SUPABASE_POOLER_USER_RE = re.compile(r"^[^.]+\.([a-z0-9-]{4,63})$")
_TARGET_QUERY_OPTIONS = frozenset(
    {
        "dbname",
        "host",
        "hostaddr",
        "load_balance_hosts",
        "port",
        "service",
        "servicefile",
        "target_session_attrs",
        "user",
    }
)
_TARGET_ENV_OPTIONS = (
    "PGHOST",
    "PGHOSTADDR",
    "PGPORT",
    "PGDATABASE",
    "PGSERVICE",
    "PGSERVICEFILE",
)


class TestEnvironmentSafetyError(RuntimeError):
    """Raised when a test target fails isolation or production-protection checks."""

    __test__ = False


def validate_safe_schema_name(schema: str) -> str:
    """Validate a PostgreSQL schema identifier and block reserved Supabase/system schemas."""
    if not _SAFE_SCHEMA_RE.fullmatch(schema):
        raise ValueError(
            f"Invalid PostgreSQL schema identifier '{schema}'. "
            "Must match ^[a-z_][a-z0-9_]{0,62}$."
        )
    if schema in _RESERVED_SYSTEM_SCHEMAS:
        raise ValueError(f"Schema '{schema}' is a protected system/Supabase schema.")
    return schema


def render_milestone1_migration_sql(
    *,
    migration_path: Path = Path("migrations/0001_milestone1_agent_system_core.sql"),
    schema: str,
) -> str:
    """Render Milestone 1 DDL for a validated isolated schema without touching public."""
    safe_schema = validate_safe_schema_name(schema)
    sql_text = migration_path.read_text(encoding="utf-8")
    # Strip outer BEGIN;/COMMIT; when executing inside an existing UnitOfWork transaction.
    lines = [
        line
        for line in sql_text.splitlines()
        if line.strip().upper() not in {"BEGIN;", "COMMIT;"}
    ]
    rendered = "\n".join(lines) + "\n"
    if safe_schema == "agent_system":
        return rendered
    return rendered.replace("agent_system", safe_schema)


def extract_supabase_project_ref(dsn: str) -> str | None:
    """Extract normalized Supabase project reference from direct or pooler DSNs."""
    try:
        parsed = urlparse(dsn.strip())
        host = (parsed.hostname or "").strip().lower()
        username = (parsed.username or "").strip().lower()
    except ValueError:
        return None

    direct_match = _SUPABASE_DIRECT_HOST_RE.fullmatch(host)
    if direct_match:
        return direct_match.group(1)

    if host.endswith(".pooler.supabase.com") or host.endswith(".pooler.supabase.co"):
        user_match = _SUPABASE_POOLER_USER_RE.fullmatch(username)
        if user_match:
            return user_match.group(1)
        return None

    return None


def _is_supabase_host(host: str) -> bool:
    return host.endswith(".supabase.co") or host.endswith(".supabase.com")


def _normalize_host(host: str) -> str:
    """Canonicalize loopback aliases and IP literals for target comparisons."""
    normalized = host.strip().lower().rstrip(".")
    if normalized == "localhost" or normalized.endswith(".localhost"):
        return "localhost"
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return normalized
    return "localhost" if address.is_loopback else address.compressed


def _parse_postgres_dsn(*, dsn: str, label: str) -> tuple[str, str, str, int]:
    """Parse the effective psycopg target, rejecting ambiguous target overrides."""
    try:
        parsed = urlparse(dsn.strip())
        if parsed.scheme not in {"postgresql", "postgres"}:
            raise TestEnvironmentSafetyError(
                f"{label} must use a valid 'postgresql' or 'postgres' scheme."
            )
        authority_host = (parsed.hostname or "").strip().lower()
        authority_db = unquote(parsed.path.lstrip("/")).strip().lower()
        authority_port = parsed.port
        query_options = {
            key.strip().lower() for key, _ in parse_qsl(parsed.query, keep_blank_values=True)
        }
    except TestEnvironmentSafetyError:
        raise
    except ValueError:
        raise TestEnvironmentSafetyError(f"{label} is malformed.") from None

    if parsed.fragment:
        raise TestEnvironmentSafetyError(f"{label} must not include a URI fragment.")
    overridden_options = query_options & _TARGET_QUERY_OPTIONS
    if overridden_options:
        raise TestEnvironmentSafetyError(
            f"{label} must not override its connection target in URI query parameters."
        )
    if not authority_host or not authority_db or "/" in authority_db:
        raise TestEnvironmentSafetyError(
            f"{label} must include one explicit hostname and database name."
        )

    try:
        conninfo = conninfo_to_dict(dsn.strip())
    except (ProgrammingError, ValueError):
        raise TestEnvironmentSafetyError(f"{label} is malformed.") from None

    host = _normalize_host(str(conninfo.get("host") or ""))
    db_name = str(conninfo.get("dbname") or "").strip().lower()
    username = str(conninfo.get("user") or "").strip().lower()
    if not host or not db_name or "," in host:
        raise TestEnvironmentSafetyError(
            f"{label} must resolve to one explicit hostname and database name."
        )
    if host != _normalize_host(authority_host) or db_name != authority_db:
        raise TestEnvironmentSafetyError(
            f"{label} has conflicting URI and effective connection targets."
        )

    raw_port = conninfo.get("port")
    try:
        port = int(raw_port) if raw_port else 5432
    except (TypeError, ValueError):
        raise TestEnvironmentSafetyError(f"{label} must use a valid TCP port.") from None
    if not 1 <= port <= 65535 or port != (authority_port or 5432):
        raise TestEnvironmentSafetyError(
            f"{label} has an invalid or conflicting TCP port."
        )
    return host, db_name, username, port


def validate_isolated_test_target(
    *,
    dsn: str,
    schema: str,
    environment: str,
    allow_destructive_cleanup: bool,
    blocked_hosts: tuple[str, ...] = (),
    allowed_hosts: tuple[str, ...] = (),
    allowed_db_names: tuple[str, ...] = (),
    app_dsn: str | None = None,
    blocked_project_refs: tuple[str, ...] = (),
    require_app_dsn: bool = False,
) -> str:
    """Fail closed unless DSN, host, project ref, DB name, environment, and schema are isolated."""
    if environment.strip().lower() == "production":
        raise TestEnvironmentSafetyError(
            "Destructive integration tests are forbidden when environment='production'."
        )
    if not allow_destructive_cleanup:
        raise TestEnvironmentSafetyError(
            "Destructive test cleanup requires explicit allow_destructive_cleanup=True."
        )

    safe_schema = validate_safe_schema_name(schema)
    if safe_schema == "agent_system":
        raise TestEnvironmentSafetyError(
            "Tests must use an isolated test schema (e.g., 'agent_system_test'), "
            "never the production 'agent_system' schema."
        )
    if re.fullmatch(r"agent_system_test(?:_[a-z0-9]+)*", safe_schema) is None:
        raise TestEnvironmentSafetyError(
            "Tests must use the dedicated 'agent_system_test' schema or a suffixed variant."
        )

    configured_target_overrides = [
        name for name in _TARGET_ENV_OPTIONS if os.environ.get(name, "").strip()
    ]
    if configured_target_overrides:
        raise TestEnvironmentSafetyError(
            "Unset PostgreSQL target override environment variables before destructive tests: "
            + ", ".join(configured_target_overrides)
        )

    if require_app_dsn and not (app_dsn and app_dsn.strip()):
        raise TestEnvironmentSafetyError(
            "DATABASE_URL must be present in the process environment for destructive "
            "test-target comparison; .env is not loaded."
        )

    host, db_name, _, port = _parse_postgres_dsn(dsn=dsn, label="Test DSN")

    test_project_ref = extract_supabase_project_ref(dsn)
    normalized_blocked_refs = {r.strip().lower() for r in blocked_project_refs if r.strip()}
    if test_project_ref and test_project_ref in normalized_blocked_refs:
        raise TestEnvironmentSafetyError(
            f"Supabase project '{test_project_ref}' is explicitly blocked for destructive tests."
        )

    if app_dsn and app_dsn.strip():
        app_host, app_db, _, app_port = _parse_postgres_dsn(
            dsn=app_dsn, label="Application DATABASE_URL"
        )
        app_project_ref = extract_supabase_project_ref(app_dsn)
        if _is_supabase_host(app_host) and app_project_ref is None:
            raise TestEnvironmentSafetyError(
                "Application DATABASE_URL has an invalid Supabase project reference."
            )
        if test_project_ref and app_project_ref and test_project_ref == app_project_ref:
            raise TestEnvironmentSafetyError(
                "NEXUS_TEST_DATABASE_URL resolves to the same Supabase project "
                f"('{test_project_ref}') as DATABASE_URL."
            )
        different_projects = bool(
            test_project_ref and app_project_ref and test_project_ref != app_project_ref
        )
        if not different_projects and (host, port, db_name) == (app_host, app_port, app_db):
            raise TestEnvironmentSafetyError(
                "NEXUS_TEST_DATABASE_URL must not match the application DATABASE_URL."
            )

    normalized_blocked = {_normalize_host(h) for h in blocked_hosts if h.strip()}
    if host in normalized_blocked:
        raise TestEnvironmentSafetyError(
            f"Database host '{host}' is explicitly blocked as a FinSight production host."
        )

    if any(marker in host for marker in _PROD_HOST_MARKERS) or any(
        marker in db_name for marker in _PROD_HOST_MARKERS
    ):
        raise TestEnvironmentSafetyError(
            f"Refusing test execution against production-labeled target ({host}/{db_name})."
        )

    normalized_allowed = {_normalize_host(h) for h in allowed_hosts if h.strip()}
    if normalized_allowed and host not in normalized_allowed:
        raise TestEnvironmentSafetyError(
            f"Database host '{host}' is not in the approved test host allowlist."
        )

    if _is_supabase_host(host) and test_project_ref is None:
        raise TestEnvironmentSafetyError(
            "Ambiguous or unparseable Supabase test DSN: missing valid project reference."
        )

    if allowed_db_names:
        normalized_dbs = {d.strip().lower() for d in allowed_db_names if d.strip()}
        if db_name not in normalized_dbs:
            raise TestEnvironmentSafetyError(
                f"Database name '{db_name}' is not in the approved test database allowlist."
            )

    if host not in _LOCALHOST_HOSTS:
        if not normalized_allowed:
            raise TestEnvironmentSafetyError(
                "Remote test database connections require non-empty NEXUS_TEST_ALLOWED_HOSTS."
            )
        if not normalized_blocked:
            raise TestEnvironmentSafetyError(
                "Remote test database connections require non-empty NEXUS_BLOCKED_PROD_HOSTS."
            )
        if host in _KNOWN_SHARED_FINSIGHT_HOSTS and host not in normalized_allowed:
            raise TestEnvironmentSafetyError(
                f"Database host '{host}' is a known shared FinSight Supabase host "
                "and is not approved for destructive tests."
            )

    return safe_schema


def validate_staging_target(
    *,
    staging_dsn: str,
    staging_project_ref: str,
    staging_allowed_db_name: str,
    staging_environment: str,
    environment: str,
    role: str = "api",
    other_non_staging_dsns: tuple[str, ...] = (),
) -> tuple[str, str, str]:
    """Fail closed unless explicit staging database configuration is isolated from production.

    Returns (host, db_name, project_ref) without ever including secrets or raw DSNs.
    """
    if staging_environment.strip().lower() != "staging":
        raise ValueError(
            "Explicit staging mode requires STAGING_ENVIRONMENT='staging'."
        )
    if environment.strip().lower() == "production":
        raise ValueError(
            "Conflicting environment settings: STAGING_ENVIRONMENT='staging' "
            "cannot be combined with ENVIRONMENT='production'."
        )

    normalized_ref = staging_project_ref.strip().lower()
    if not normalized_ref or not _STAGING_PROJECT_REF_RE.fullmatch(normalized_ref):
        raise ValueError(
            "STAGING_PROJECT_REF must be explicitly configured as a valid project reference."
        )
    if normalized_ref == PRODUCTION_SUPABASE_PROJECT_REF:
        raise ValueError(
            "STAGING_PROJECT_REF must not equal the production Supabase project reference."
        )

    allowed_db = staging_allowed_db_name.strip().lower()
    if not allowed_db:
        raise ValueError("STAGING_ALLOWED_DB_NAME must be explicitly configured.")

    if not staging_dsn or not staging_dsn.strip():
        var_name = "STAGING_WORKER_DATABASE_URL" if role == "worker" else "STAGING_DATABASE_URL"
        raise ValueError(
            f"{var_name} must be explicitly configured for staging {role} connections; "
            "fallback to production DATABASE_URL is forbidden."
        )

    label = f"Staging {role} DSN"
    try:
        host, db_name, _, port = _parse_postgres_dsn(dsn=staging_dsn, label=label)
    except TestEnvironmentSafetyError as exc:
        raise ValueError(str(exc)) from None

    if db_name != allowed_db:
        raise ValueError(
            f"{label} database name '{db_name}' does not match STAGING_ALLOWED_DB_NAME "
            f"('{allowed_db}')."
        )

    if any(marker in host for marker in _PROD_HOST_MARKERS) or any(
        marker in db_name for marker in _PROD_HOST_MARKERS
    ):
        raise ValueError(
            f"Refusing staging {role} connection to production-labeled target ({host}/{db_name})."
        )

    dsn_ref = extract_supabase_project_ref(staging_dsn)
    if _is_supabase_host(host) and dsn_ref is None:
        raise ValueError(
            f"{label} targets a Supabase host without a valid project reference."
        )
    if dsn_ref is not None:
        if dsn_ref == PRODUCTION_SUPABASE_PROJECT_REF:
            raise ValueError(
                f"{label} targets the production Supabase project and is forbidden."
            )
        if dsn_ref != normalized_ref:
            raise ValueError(
                f"{label} project reference '{dsn_ref}' conflicts with STAGING_PROJECT_REF "
                f"('{normalized_ref}')."
            )

    for other_dsn in other_non_staging_dsns:
        if not other_dsn or not other_dsn.strip():
            continue
        if staging_dsn.strip() == other_dsn.strip():
            raise ValueError(
                f"{label} must not reuse DATABASE_URL or WORKER_DATABASE_URL."
            )
        other_ref = extract_supabase_project_ref(other_dsn)
        if other_ref and other_ref == normalized_ref:
            raise ValueError(
                f"STAGING_PROJECT_REF '{normalized_ref}' conflicts with configured "
                "non-staging DATABASE_URL/WORKER_DATABASE_URL."
            )
        try:
            other_host, other_db, _, other_port = _parse_postgres_dsn(
                dsn=other_dsn, label="Non-staging DSN"
            )
        except TestEnvironmentSafetyError:
            continue
        if (host, port, db_name) == (other_host, other_port, other_db):
            raise ValueError(
                f"{label} resolves to the same target ({host}:{port}/{db_name}) as "
                "non-staging DATABASE_URL/WORKER_DATABASE_URL."
            )

    return host, db_name, (dsn_ref or normalized_ref)
