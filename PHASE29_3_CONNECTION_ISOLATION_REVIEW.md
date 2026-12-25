# Phase 29.3 — Connection Isolation Review

**Date:** 2026-12-24
**Scope:** Inspection of `src/config/settings.py`, `src/data_access/db.py`, `src/data_access/test_safety.py`, `src/config/logging.py`, `src/main.py`, `src/worker.py`, `.env.example`, and `.gitignore`.

---

## 1. Existing Connection Selection Paths

1. **API Connection (`src/main.py` → `PostgresDatabase(resolved_settings)`):**
   - Previously read only `settings.database_url`.
   - Now calls `resolve_database_dsn(settings, role="api")`. When `STAGING_ENVIRONMENT=staging`, it requires and validates `STAGING_DATABASE_URL` via `validate_staging_target(...)` and **never** falls back to `DATABASE_URL`.
2. **Worker Connection (`src/worker.py` → `PostgresDatabase(settings, role="worker")`):**
   - Previously read `settings.worker_database_url or settings.database_url` (with a `Settings` invariant requiring `worker_database_url != database_url` in staging/production worker mode).
   - Now calls `resolve_database_dsn(settings, role="worker")`. When `STAGING_ENVIRONMENT=staging`, it requires and validates `STAGING_WORKER_DATABASE_URL` separately from `STAGING_DATABASE_URL` and **never** falls back to `STAGING_DATABASE_URL`, `WORKER_DATABASE_URL`, or `DATABASE_URL`.
3. **Test Connection (`src/data_access/test_safety.py` → `validate_isolated_test_target(...)`):**
   - Uses `NEXUS_TEST_DATABASE_URL`, requires `agent_system_test*` schema, blocks `environment="production"`, blocks matching project refs with `DATABASE_URL`, and blocks `NEXUS_BLOCKED_PROD_PROJECT_REFS` / `NEXUS_BLOCKED_PROD_HOSTS`.

## 2. Isolation Guarantees Implemented

- **Known Production Ref Blocked:** `PRODUCTION_SUPABASE_PROJECT_REF = "ncfzjltffljconwihvpk"` is explicitly rejected in both `STAGING_PROJECT_REF` and extracted DSN project references.
- **No URL-Substring Heuristic Reliance:** Staging identity is not inferred from `"staging"` in a URL; it requires explicit `STAGING_ENVIRONMENT=staging`, explicit `STAGING_PROJECT_REF`, explicit `STAGING_ALLOWED_DB_NAME`, and matching Supabase project ref extraction.
- **Fail-Closed Conflict Detection:**
  - `STAGING_ENVIRONMENT=staging` combined with `ENVIRONMENT=production` fails closed.
  - `STAGING_DATABASE_URL` or `STAGING_WORKER_DATABASE_URL` matching `DATABASE_URL` or `WORKER_DATABASE_URL` (by raw value, Supabase project ref, or `(host, port, db_name)`) fails closed.
  - Production-labeled host or database names (`prod`, `production`, `live`) fail closed.
- **Secret Safety:**
  - `Settings` stores `staging_database_url` and `staging_worker_database_url` as `SecretStr`.
  - `src/config/logging.py` scrubs `worker_database_url`, `staging_database_url`, `staging_worker_database_url`, `nexus_test_database_url`, and any key containing `database_url`.
  - Validation exceptions never include DSNs, usernames, or passwords.
- **Production Runtime Unchanged:** When `STAGING_ENVIRONMENT` is unset (`""`), `Settings` and `PostgresDatabase` preserve existing `development` / `production` runtime behavior.
