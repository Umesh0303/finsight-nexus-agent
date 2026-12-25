"""Read-only staging database connection verification tool (Phase 29.3).

Never executes migrations, DDL, INSERT, UPDATE, DELETE, or falls back to production.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import psycopg

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from src.data_access.test_safety import validate_staging_target  # noqa: E402


def verify_staging_connection() -> int:
    """Validate staging environment config and run a read-only identity query."""
    staging_dsn = os.environ.get("STAGING_DATABASE_URL", "").strip()
    staging_env = os.environ.get("STAGING_ENVIRONMENT", "").strip()
    staging_ref = os.environ.get("STAGING_PROJECT_REF", "").strip()
    staging_db = os.environ.get("STAGING_ALLOWED_DB_NAME", "").strip()
    app_env = os.environ.get("ENVIRONMENT", "development").strip()
    other_dsns = (
        os.environ.get("DATABASE_URL", "").strip(),
        os.environ.get("WORKER_DATABASE_URL", "").strip(),
    )

    if not staging_dsn and not staging_env and not staging_ref:
        print(
            json.dumps(
                {
                    "status": "NOT_CONFIGURED",
                    "message": (
                        "Staging credentials are not configured in environment variables; "
                        "no remote connection attempted."
                    ),
                }
            )
        )
        return 0

    try:
        host, expected_db, project_ref = validate_staging_target(
            staging_dsn=staging_dsn,
            staging_project_ref=staging_ref,
            staging_allowed_db_name=staging_db,
            staging_environment=staging_env,
            environment=app_env,
            role="api",
            other_non_staging_dsns=other_dsns,
        )
    except ValueError as exc:
        print(json.dumps({"status": "INVALID_CONFIGURATION", "error": str(exc)}))
        return 1

    try:
        with psycopg.connect(staging_dsn, autocommit=False, connect_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT current_database(), current_user, session_user, version()"
                )
                row = cur.fetchone()
            conn.rollback()
    except psycopg.Error as exc:
        print(
            json.dumps(
                {
                    "status": "CONNECTION_FAILED",
                    "host": host,
                    "project_ref": project_ref,
                    "error_type": type(exc).__name__,
                }
            )
        )
        return 1

    if not row or str(row[0]).strip().lower() != expected_db:
        print(
            json.dumps(
                {
                    "status": "IDENTITY_MISMATCH",
                    "expected_database": expected_db,
                    "actual_database": str(row[0]) if row else None,
                }
            )
        )
        return 1

    print(
        json.dumps(
            {
                "status": "VERIFIED",
                "host": host,
                "project_ref": project_ref,
                "database": str(row[0]),
                "current_user": str(row[1]),
                "session_user": str(row[2]),
                "postgres_version": str(row[3]).split()[0:2],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(verify_staging_connection())
