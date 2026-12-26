# Phase 29.5 — Staging Deployment & End-to-End Verification Report

**Date:** 2026-12-25
**Baseline Commit:** `dc66ed7` (`feat(atlas): prepare secure live aggregate gateway and staging isolation`)
**Scope:** Pre-deployment staging verification of Phase 29 ATLAS live aggregate gateway (`migrations/0009_phase29_atlas_live_aggregate_gateway.sql`) and Phase 29.3 staging connection isolation.

---

## 1. Environment Verification Results

- **Runtime Settings (`Settings()`):**
  - `environment`: `"development"`
  - `persistence_backend`: `"memory"`
  - `enable_live_agent_data`: `false`
  - `staging_environment`: `""`
  - `has_staging_project_ref`: `false`
  - `has_staging_db_url`: `false`
  - `has_staging_worker_db_url`: `false`
  - `has_nexus_test_db_url`: `false`
- **Staging Connection Verification (`scripts/phase29_3_verify_staging_connection.py`):**
  - Result: `{"status": "NOT_CONFIGURED", "message": "Staging credentials are not configured in environment variables; no remote connection attempted."}` (exit code `0`).
  - No remote Supabase connection (staging or production) was attempted.

---

## 2. Migration Status

- `migrations/0009_phase29_atlas_live_aggregate_gateway.sql`: **Not executed remotely** (no staging Supabase project/DSN configured).
- `migrations/rollback_0009_phase29_atlas_live_aggregate_gateway.sql`: **Intact** (verified non-cascading drops for the 4 Phase 29 objects only).
- `phase29_2_staging_preflight.sql` and `phase29_atlas_verify.sql`: **Intact** (read-only `SELECT` scripts ready for human execution in the dedicated staging SQL Editor).

---

## 3. Security & Isolation Results

- **Production Protection (`src/data_access/test_safety.py`, `src/config/settings.py`, `src/data_access/db.py`):**
  - Production Supabase project ref (`ncfzjltffljconwihvpk`) is explicitly blocked in `validate_staging_target(...)`.
  - Explicit staging mode (`STAGING_ENVIRONMENT=staging`) fails closed when `STAGING_DATABASE_URL`, `STAGING_WORKER_DATABASE_URL` (worker mode), `STAGING_PROJECT_REF`, or `STAGING_ALLOWED_DB_NAME` is missing, invalid, or conflicts with `DATABASE_URL` / `WORKER_DATABASE_URL` / `ENVIRONMENT=production`.
  - No fallback from staging to production `DATABASE_URL` exists.
- **Secret & Log Redaction (`src/config/logging.py`):**
  - `_scrub_sensitive_fields` redacts `database_url`, `worker_database_url`, `staging_database_url`, `staging_worker_database_url`, `nexus_test_database_url`, and keys containing `secret`, `token`, `password`, `api_key`, or `database_url`.
  - Validation exceptions do not include DSNs or passwords.

---

## 4. Atlas Gateway Verification Results

- **SQL Gateway Invariants (`tests/phase29/test_phase29_atlas_migration_invariants.py`):**
  - Static assertions passed for `BEGIN`/`COMMIT`, `SECURITY DEFINER`, `SET search_path = ''`, `admin`/`business_analyst` role enforcement (`42501`), zero dynamic `EXECUTE`, `p_min_cohort_size < 5`, paired dates, 7-day window (`< 6`), atomic `ON CONFLICT` 30/hr budget (`54000`), `md5` audit logging, `FORCE ROW LEVEL SECURITY`, and narrow `EXECUTE` grants (`nexus_api_role`, `nexus_worker_role` only).
- **Application Role Policies (`src/permissions/policies.py`):**
  - `DashboardRole.ADMIN` (`DataScope.ADMIN_SCOPE`) and `DashboardRole.BUSINESS_ANALYST` (`DataScope.BUSINESS_SCOPE`) are permitted for `AgentName.ATLAS`.
  - `DashboardRole.RISK_ANALYST` remains denied for `ATLAS` and `FINN`.
- **Application Live Fetcher Status (`src/data_access/live_tool_fetchers.py`):**
  - `fetch_merchant_analytics` and `fetch_customer_segmentation` currently raise `UnsupportedLiveAnalyticsError` (`status_code=501`); Python-layer calls to `agent_system.gw_get_merchant_analytics` and `agent_system.gw_get_customer_segments` are not yet wired (intentionally deferred until after `0009` staging verification, per `PHASE29_PRE_EXECUTION_CHECKLIST.md`).
- **Live Staging SQL Execution:**
  - **Not Executed / Skipped** (`test_staging_atlas_gw_functions_placeholder` skipped because `NEXUS_TEST_DATABASE_URL` is unset).

---

## 5. Automated Test & Static Analysis Results

| Check | Command | Result |
| --- | --- | --- |
| Ruff Lint | `.\.venv\Scripts\ruff.exe check .` | Passed (`All checks passed!`) |
| Mypy Typecheck | `.\.venv\Scripts\mypy.exe src` | Passed (`Success: no issues found in 113 source files`) |
| Phase 29 Suite | `.\.venv\Scripts\python.exe -m pytest -q tests/phase29` | `16 passed, 1 skipped` (`test_staging_atlas_gw_functions_placeholder` skipped) |
| DB Safety & Worker Suite | `.\.venv\Scripts\python.exe -m pytest -q tests/phase10/test_db_pool_safeguards.py tests/phase18/test_phase18_2_2_remediation.py tests/phase23/test_phase23_1_readiness_and_worker.py` | `15 passed, 1 skipped` (local PG integration test skipped without `NEXUS_RUN_LOCAL_PG_TESTS=1`) |
| Full Regression Suite | `.\.venv\Scripts\python.exe -m pytest -q` | `636 passed, 11 skipped, 1 warning in 54.30s` |

---

## 6. Known Limitations & Blockers

1. **No Provisioned Staging Supabase Environment Configured:** `STAGING_DATABASE_URL`, `STAGING_WORKER_DATABASE_URL`, `STAGING_PROJECT_REF`, `STAGING_ENVIRONMENT`, and `NEXUS_TEST_DATABASE_URL` are unset, blocking live execution of `0009`, `phase29_atlas_verify.sql`, and live staging security tests (`42501`, `< 5` cohort suppression, `54000` budget limit, audit logging).
2. **Live ATLAS Python Fetchers Not Yet Implemented:** `src/data_access/live_tool_fetchers.py` still returns `501` (`UnsupportedLiveAnalyticsError`) and does not yet invoke `agent_system.gw_get_merchant_analytics` or `agent_system.gw_get_customer_segments`.

---

## 7. Deployment Readiness Decision

**Decision:** `BLOCKED FOR LIVE STAGING EXECUTION — LOCAL SAFEGUARDS & REGRESSION SUITE VERIFIED`

- Local code, SQL migration drafts, rollback scripts, connection-isolation guards, and all `636` offline regression tests are verified.
- Production remains untouched (`ENABLE_LIVE_AGENT_DATA=false`, `PERSISTENCE_BACKEND=memory`).
- Live staging deployment and ATLAS live-analytics rollout remain blocked pending:
  1. Human provisioning of the dedicated staging Supabase project per `PHASE29_3_SUPABASE_STAGING_SETUP.md`.
  2. Execution of `phase29_2_staging_preflight.sql`, `migrations/0009_phase29_atlas_live_aggregate_gateway.sql`, and `phase29_atlas_verify.sql` in staging.
  3. Live execution of the staging security test plan (`PHASE29_2_STAGING_SECURITY_TEST_PLAN.md`) and implementation of live ATLAS fetchers in `src/data_access/live_tool_fetchers.py`.
