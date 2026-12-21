# PHASE 18.3.4 — ATLAS Ownership Decision and Local Migration Hardening Report

**Final Decision:** **ALL LOCALLY ADDRESSABLE CONDITIONS RESOLVED** *(Only owner-supplied external Query 8 trigger evidence remains before staging execution review)*  
**Remote Supabase Execution:** **NO-GO** (Zero remote Supabase connections, SQL executions, Render deployments, or Git commits/pushes occurred)

---

## 1. ATLAS Function Ownership Decision — **Retain Option 2 (`0005` Tightly Scoped `SECURITY DEFINER`)**

| Criterion | Option 2 (Current `0005` Migration-Owner `SECURITY DEFINER`) | Option 3 (Dedicated `nexus_atlas_owner` Role) |
|---|---|---|
| **Role Membership & Inheritance** | Uses existing `nexus_api_role` / `nexus_worker_role` (`NOLOGIN`, separated) and `nexus_api_login` / `nexus_worker_login`. Zero new roles. | Adds a new role (`nexus_atlas_owner`) and requires migration runner membership/transfer (`ALTER FUNCTION/TABLE ... OWNER TO`). |
| **Superuser & `BYPASSRLS`** | Neither `nexus_*` role is superuser or `BYPASSRLS`. Migration owner (`postgres` in Supabase) runs `SECURITY DEFINER` with `SET search_path = ''`. | `nexus_atlas_owner` would be `NOBYPASSRLS`, requiring explicit `SELECT` grants + RLS policies on `public.customers`, `public.transactions`, and `public.merchants`. |
| **Financial `SELECT` & Write Protections** | `gw_get_*` reads only `public.merchants`, `customers`, `transactions` (zero `public.*` DML); `nexus_*_role` has zero DML on `public.*`. | Same read-only SQL body, but expands `public.*` RLS policy surface to include `nexus_atlas_owner`. |
| **Budget & Audit Writes + `FORCE RLS`** | `agent_system.atlas_query_budgets` & `atlas_query_audit` have `FORCE ROW LEVEL SECURITY` + `REVOKE ALL FROM PUBLIC`; `nexus_api_login` has zero direct access. | Same, except `nexus_atlas_owner` would require explicit `ALL` or RLS policies on `atlas_query_*`. |
| **`search_path` & `EXECUTE` Grants** | `SET search_path = ''`, all objects schema-qualified, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO nexus_api_role, nexus_worker_role`. | Identical. |
| **Rollback Dependencies** | Zero changes needed (`rollback_agent_system.sql` + `rollback_nexus_roles.sql`). | Would require updating `rollback_nexus_roles.sql` and `0005` ownership teardown. |

**Justification:** Option 2 introduces **no concrete security defect**, matches existing Supabase/NEXUS `SECURITY DEFINER` helpers (`public.is_admin()`, `public.is_active_user()`, `agent_system.read_user_profile_status(UUID)`), avoids expanding `public.*` RLS policy surface, and preserves clean rollback dependencies. No SQL ownership change is needed.

---

## 2. Consecutive Double-Run Migration Verification (PostgreSQL 18.6)

### Execution Sequence
1. `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`
2. `PHASE16_RLS_MIGRATION_DRAFT.sql`
3. `migrations/0001_milestone1_agent_system_core.sql`
4. `migrations/0002_milestone2_runtime_roles_and_rls.sql`
5. `migrations/0003_milestone3_readonly_data_gateway.sql`
6. `migrations/0004_phase18_2_public_function_hardening.sql`
7. `migrations/0005_phase18_2_atlas_and_public_rls.sql`

### Consecutive Double-Run Results (`tests/phase18/test_phase18_3_4_idempotency.py`)
- **Run 1 (Full Sequence):** Succeeded cleanly.
- **Intentionally One-Time Migration Identified (`PHASE16_RLS_MIGRATION_DRAFT.sql`):** Re-running `PHASE16_RLS_MIGRATION_DRAFT.sql` *after* `0005` intentionally aborts fail-closed (`RaiseException: Phase 16.5 preflight aborted: 5 unexpected RLS policy/policies found on target public tables`) because `0005` adds the 5 `p_nexus_*` policies to `public.*`.
  - **Required Migration Tracking Mechanism:** Staging/production execution must record applied migrations in a tracking table (e.g., `supabase_migrations.schema_migrations` or `agent_system.schema_migrations`) so `PHASE16_RLS_MIGRATION_DRAFT.sql` is executed once prior to `0005` and skipped on subsequent runs.
- **Run 2 (`PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` + `0001` -> `0002` -> `0003` -> `0004` -> `0005`):** Succeeded cleanly with **100% identical before/after catalog snapshots** (`snap_after_second == snap_after_first`):
  - `pg_roles` (`nexus_*` roles, flags, memberships): Identical.
  - `pg_policies` (`public` + `agent_system`): Identical (zero duplicate policies).
  - `pg_trigger` (`public` + `agent_system`): Identical (`trg_rag_documents_updated_at` & `trg_audit_logs_append_only` intact).
  - `information_schema.table_privileges`: Identical (zero unintended privilege expansion).
  - `pg_proc` ownership & `prosecdef`: Identical.
  - `pg_constraint` (`agent_system`): Identical (zero duplicate constraints).
- **Clean Rollback:** `rollback_phase18_2_public_policies.sql` -> `rollback_agent_system.sql` -> `rollback_nexus_roles.sql` -> `PHASE16_RLS_ROLLBACK_DRAFT.sql` succeeded without `CASCADE`.

---

## 3. Newly Executed Verification Results (After Final Edits)

| Check | Command | Result |
|---|---|---|
| Phase 18 + Phase 16 PG 18.6 Suite | `$env:NEXUS_RUN_LOCAL_PG_TESTS='1'; .venv\Scripts\python.exe -m pytest tests\phase18\ tests\phase16\test_live_postgres_rls.py -v` | **18 passed, 0 failed, 0 skipped** (29.39s) |
| Full Offline Test Suite | `.venv\Scripts\python.exe -m pytest -q` | **548 passed, 0 failed, 9 skipped** (38.20s; skipped = PG-gated tests) |
| Ruff Lint | `.venv\Scripts\ruff.exe check src tests` | **Passed** (`All checks passed!`) |
| Mypy Type Check | `.venv\Scripts\mypy.exe src` | **Passed** (`Success: no issues found in 105 source files`) |
| Python Compilation | `.venv\Scripts\python.exe -m compileall -q src tests` | **Passed** (exit code 0) |
| Git Whitespace Check | `git diff --check` | **Passed** (exit code 0) |

---

## 4. Remaining External Trigger Evidence & Outstanding Risks

- **9 Missing Query 8 Triggers:** Still **REQUIRES EXTERNAL EVIDENCE** from Supabase via the read-only export:
  ```sql
  SELECT n.nspname AS schema_name, c.relname AS table_name, t.tgname AS trigger_name,
         t.tgenabled, pg_get_triggerdef(t.oid) AS trigger_def
  FROM pg_trigger t
  JOIN pg_class c ON c.oid = t.tgrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE NOT t.tgisinternal AND n.nspname = 'public'
  ORDER BY c.relname, t.tgname;
  ```
- **Outstanding Risks:** (1) 9 un-exported live triggers; (2) backend-private `nexus_api_login`/`nexus_worker_login` credential assumption for `nexus.actor_*` GUCs; (3) overlapping 7-day window differencing within the 30/hour ATLAS budget.
- **Remote Supabase Execution:** Remains **NO-GO** until owner supplies the Query 8 trigger export and explicitly authorizes staging execution.
