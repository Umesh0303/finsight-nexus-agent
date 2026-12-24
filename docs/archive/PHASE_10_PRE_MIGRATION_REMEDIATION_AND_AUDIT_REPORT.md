# Phase 10 — Pre-Migration Safety Remediation & Independent Audit Report

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Architecture:** Shared FinSight AI Supabase Project (`public` = FinSight, `agent_system` = NEXUS, `ADR-09`)
**Audit Verdict:** **APPROVED FOR MILESTONE 1 MIGRATION EXECUTION (WITH MANUAL P0 DASHBOARD CHECKS; NOT PRODUCTION READY)**

---

## 1. Test-Safety Remediation (`src/data_access/test_safety.py`)

- **Hardened `validate_isolated_test_target`:**
  - Rejects `NEXUS_TEST_DATABASE_URL` when it matches `DATABASE_URL` (`app_dsn` string match or matching `(hostname, db_name, username)`).
  - Rejects non-localhost remote test DSNs unless **both** `NEXUS_TEST_ALLOWED_HOSTS` and `NEXUS_BLOCKED_PROD_HOSTS` are non-empty.
  - Rejects known shared FinSight pooler host (`<SUPABASE_POOLER_HOST>`) unless explicitly allowlisted alongside non-empty `blocked_hosts` and a distinct `app_dsn` identity.
  - Preserves localhost testing (`localhost`, `127.0.0.1`, `::1`), production-marker blocking (`prod`, `production`, `live`), `environment="production"` rejection, `schema="agent_system"` rejection, and `allow_destructive_cleanup=True` enforcement.
- **Updated Fixture & Regression Tests:**
  - `tests/phase10/test_milestone1_postgres_persistence.py` passes `app_dsn` into `validate_isolated_test_target` before any DB operation.
  - `tests/phase10/test_test_safety_hardening.py` adds 8 unit tests covering all required isolation scenarios.

---

## 2. Shared Database Connection Safeguards (`src/config/settings.py`, `src/data_access/db.py`)

- **Bounded Settings (`src/config/settings.py`):**
  - `database_pool_min_size`: `1` (`ge=1, le=10`)
  - `database_pool_max_size`: `5` (`ge=1, le=20`), with model invariant `database_pool_min_size <= database_pool_max_size`.
  - `database_connect_timeout_seconds`: `5.0` (`ge=1.0, le=30.0`)
  - `database_statement_timeout_ms`: `8000` (`ge=500, le=60000`)
  - `database_lock_timeout_ms`: `5000` (`ge=250, le=30000`)
  - `database_prepare_threshold`: `None` (preserved for Supavisor Transaction Pooler compatibility).
- **Pool Enforcement (`src/data_access/db.py`):** `PostgresDatabase` passes `connect_timeout` and `options="-c statement_timeout=... -c lock_timeout=..."` to `AsyncConnectionPool`.
- **Assumptions Note:** Free-tier Supabase connection limits vary by pooler mode and active FinSight traffic and were not queried/invented; conservative defaults (`max_size=5`, `8s` statement timeout, `5s` lock timeout) limit per-process pool footprint until Milestone 5/8 load testing.
- **Tests:** `tests/phase10/test_db_pool_safeguards.py` verifies defaults, bounds rejection, and `PostgresDatabase` pool kwargs.

---

## 3. Schema Isolation & Default Privileges Review (`migrations/0001_milestone1_agent_system_core.sql`)

- **Verified in `0001_milestone1_agent_system_core.sql`:**
  - Explicit `agent_system` qualification on all objects; zero `public.*` modifications.
  - `REVOKE ALL` on `SCHEMA`, `ALL TABLES`, `ALL SEQUENCES`, and `ALL FUNCTIONS` in `agent_system` from `PUBLIC`, plus conditional `DO $$ ... $$` revocations for `anon` and `authenticated`.
  - `agent_system.prevent_audit_mutation()` hardened with `SET search_path = ''`.
- **Recommended `ALTER DEFAULT PRIVILEGES` for Milestone 2 (`0002_rls_roles_and_profile_rpc.sql`):**
  ```sql
  ALTER DEFAULT PRIVILEGES IN SCHEMA agent_system REVOKE ALL ON TABLES FROM PUBLIC;
  ALTER DEFAULT PRIVILEGES IN SCHEMA agent_system REVOKE ALL ON SEQUENCES FROM PUBLIC;
  ALTER DEFAULT PRIVILEGES IN SCHEMA agent_system REVOKE ALL ON FUNCTIONS FROM PUBLIC;
  ```

---

## 4. Backup, Verification & Rollback Artifacts (`scripts/db/`)

1. `scripts/db/backup_agent_system.ps1` — Repeatable schema-scoped `pg_dump --schema=agent_system --format=custom` backup + `pg_restore --list` verification (includes explicit warning that schema-scoped exports do not replace a full Supabase project backup).
2. `scripts/db/pre_migration_collision_check.sql` — Read-only pre-migration check for `agent_system` object collisions and `public` table baseline.
3. `scripts/db/post_migration_verify.sql` — Read-only verification of all 9 tables, `fencing_token_seq`, `trg_audit_logs_append_only`, `prevent_audit_mutation()` `search_path`, and `PUBLIC`/`anon`/`authenticated` privilege revocations.
4. `scripts/db/rollback_agent_system.sql` — Rollback drops known NEXUS-owned `agent_system` objects and ends with `DROP SCHEMA ... RESTRICT`; it does not use `CASCADE` or restore data.

---

## 5. Milestone 1 Migration Review (`migrations/0001_milestone1_agent_system_core.sql`)

- **Transaction Safety:** Wrapped in `BEGIN; ... COMMIT;` (atomic standalone execution; `render_milestone1_migration_sql` strips outer `BEGIN;`/`COMMIT;` for `PostgresUnitOfWork`).
- **Idempotency & Collision Safety:** Uses `IF NOT EXISTS`, `CREATE OR REPLACE FUNCTION`, and `DROP TRIGGER IF EXISTS ...; CREATE TRIGGER ...`; pre-migration read-only check confirmed `agent_system` does not currently exist.
- **Constraints, Sequences & Triggers:** All 9 tables, `fencing_token_seq`, `is_mock = TRUE` / `execution_mode = 'mock_adapter'` checks, `ON DELETE RESTRICT` financial audit FKs, and `trg_audit_logs_append_only` match `src/data_access/postgres_repos.py` and PostgreSQL 17 / Supavisor (`prepare_threshold=None`).

---

## 6. Verification & Independent Audit Results

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 100 source files`
- **Full Non-Destructive Pytest Suite (`.venv\Scripts\pytest.exe -q`):** `373 passed, 3 skipped, 3 warnings in 35.46s` (the 3 live PostgreSQL integration tests in `tests/phase10/test_milestone1_postgres_persistence.py` remain skipped with `NEXUS_TEST_DATABASE_URL` unset).
- **`git diff --check -- src tests migrations scripts`:** Exited with code `0`.
- **Secret Scan:** `0` credential matches across `src/`, `tests/`, `migrations/`, `scripts/`, and `docs/`.

### Audit Findings Summary
- **Critical:** None.
- **High (Pre-Runtime Blocker Only):** `HIGH-SHARED-01` remains open until Milestone 2 creates `nexus_api_role`/`nexus_worker_role`, RLS policies, and `read_user_profile_status` (`PERSISTENCE_BACKEND` remains `"memory"`).
- **Medium:** `MED-SHARED-01` (shared Supabase Free-tier pool/resource limits — mitigated locally by bounded `max_size=5` and timeouts; Pro/PITR verification required before production) and `MED-SHARED-02` (project-wide PITR — mitigated by `scripts/db/backup_agent_system.ps1` + Dashboard backup). `MED-SHARED-03` is **RESOLVED**.
- **Low:** `LOW-SHARED-01` (manual Dashboard check that `agent_system` is excluded from PostgREST `pgrst.db_schemas` before M1 execution).

---

## 7. Remaining Blockers Before Execution / Production

1. **Before Milestone 1 Execution (P0 Manual Gate):** Confirm Supabase Dashboard backup/snapshot and verify `agent_system` is excluded from PostgREST Exposed Schemas (`pgrst.db_schemas`).
2. **Before Enabling `PERSISTENCE_BACKEND="postgres"`:** Complete Milestone 2 (`nexus_api_role`, `nexus_worker_role`, `ALTER DEFAULT PRIVILEGES`, RLS policies, `read_user_profile_status`).
3. **Before Production (Milestones 5–9):** Verify Supabase Pro/PITR tier, run schema-scoped restore drill, and complete Redis/Worker/staging load validation.
