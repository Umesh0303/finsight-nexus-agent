# Phase 29.2 — Environment & Production Safety Review

**Date:** 2026-12-24
**Scope:** Inspection of `.env.example`, `src/config/settings.py`, `src/data_access/test_safety.py`, and process environment flags (zero secret values inspected or printed).

---

## 1. Environment Configuration Findings

- **Process Environment Check (Boolean Presence Only):**
  - `DATABASE_URL`: `False` (not set in this tool subshell)
  - `WORKER_DATABASE_URL`: `False`
  - `NEXUS_TEST_DATABASE_URL`: `False`
  - `NEXUS_TEST_ALLOWED_HOSTS`: `False`
  - `NEXUS_BLOCKED_PROD_HOSTS`: `False`
  - `NEXUS_TEST_ALLOWED_DB_NAMES`: `False`
  - `NEXUS_BLOCKED_PROD_PROJECT_REFS`: `False`
- **Dedicated Staging Variable:** `Settings` (`src/config/settings.py`) does **not** define a separate `STAGING_DATABASE_URL`; it defines `database_url`, `worker_database_url`, and `nexus_test_database_url`.

---

## 2. Production Protection (`src/data_access/test_safety.py`)

`validate_isolated_test_target(...)` already provides strong fail-closed protection for destructive/isolated tests:
1. Rejects `environment == 'production'`.
2. Rejects `schema == 'agent_system'` (requires `agent_system_test*`).
3. Rejects `PGHOST`, `PGHOSTADDR`, `PGPORT`, `PGDATABASE`, `PGSERVICE`, `PGSERVICEFILE` overrides.
4. Extracts Supabase project refs (`extract_supabase_project_ref`) and rejects if `NEXUS_TEST_DATABASE_URL` matches `DATABASE_URL`'s project ref or appears in `NEXUS_BLOCKED_PROD_PROJECT_REFS` / `NEXUS_BLOCKED_PROD_HOSTS`.
5. Rejects host/DB names containing `prod`, `production`, or `live`.
6. Never falls back to `DATABASE_URL` when `NEXUS_TEST_DATABASE_URL` is unset.

**Gap Noted:** There is no automatic mechanism to verify whether a manually opened Supabase SQL Editor tab is staging vs. production — the human operator must explicitly verify the project ref (`ncfzjltffljconwihvpk` vs. dedicated staging ref) before running `phase29_2_staging_preflight.sql` and `0009`.
