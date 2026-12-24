# PHASE 18.4.1 — Staging Database Preflight and Migration Execution Preparation Report

**Final Decision:** **NOT READY FOR STAGING EXECUTION**  
**Mode:** Strictly Read-Only Preflight (Zero remote DB connections opened; zero migrations executed; zero Render/Supabase/Git changes)

---

## 1. Requirement Classification Summary

| Section | Requirement | Classification | Summary |
|---|---|---|---|
| 1 | Verify staging target | **FAIL** | Local `Settings()` has `environment='development'`, `persistence_backend='memory'`, `task_execution_mode='inline'`, `DATABASE_URL` pointing to `<SUPABASE_POOLER_HOST>:6543` (`db='postgres'`) as privileged `postgres.<SUPABASE_PROJECT_REF>` (shared FinSight Supabase project, not an isolated staging DB or `nexus_api_login`), and `WORKER_DATABASE_URL` is unset (`False`). Stopped per safety rule. |
| 2 | Verify existing database state | **REQUIRES EXTERNAL EVIDENCE** | Stopped at Section 1; no approved read-only staging connection is configured to inspect live PostgreSQL version, roles, grants, RLS, tables, functions, triggers, indexes, or migration ledger. |
| 3 | Verify the 13 original triggers | **REQUIRES EXTERNAL EVIDENCE** | 4 synthetic triggers were tested locally in PG 18.6; the 9 missing Query 8 trigger definitions have not yet been exported from Supabase. |
| 4 | Verify ATLAS ownership | **REQUIRES EXTERNAL EVIDENCE** | `migrations/0005` is not applied remotely; live staging ownership/privileges for `gw_get_merchant_analytics` and `gw_get_customer_segments` cannot be inspected yet. |
| 5 | Proposed migration execution plan | **PASS** *(Local Plan)* | Complete execution sequence, one-time vs repeatable classification, preflight-only scripts, and rollback order are prepared below. |

---

## 2. Section 1 — Staging Target Inspection Evidence (Redacted)

Inspected safely via `src.config.settings.Settings()` without printing `.env` contents, passwords, or raw secrets:
- `environment`: `'development'`
- `persistence_backend`: `'memory'`
- `task_execution_mode`: `'inline'`
- `has_db_url`: `True` (`host`: `<SUPABASE_POOLER_HOST>`, `port`: `6543`, `db_name`: `'postgres'`, `user`: `'postgres.<SUPABASE_PROJECT_REF>'`)
- `has_worker_db_url`: `False` (`worker_user`: `None`)
- `has_supabase_url`: `True`

**Why Section 1 Failed & Stopped:**
1. The configured `DATABASE_URL` authenticates as the privileged `postgres.<SUPABASE_PROJECT_REF>` role against the shared FinSight Supabase project, **not** as `nexus_api_login` or an approved read-only inspection role, and **not** against an isolated staging database.
2. `WORKER_DATABASE_URL` (`nexus_worker_login`) is not configured.
3. Connecting to `<SUPABASE_POOLER_HOST>` as `postgres.<SUPABASE_PROJECT_REF>` risks targeting the shared FinSight database without an isolated staging boundary. Per Phase 18.4.1 instructions (*"If the target cannot be identified safely, STOP"*), no remote connection was opened.

---

## 3. Sections 2, 3 & 4 — Required External Evidence (Owner-Executed Read-Only Queries)

Before re-running Phase 18.4.1, the owner must confirm the staging target and provide read-only outputs for:
1. **PostgreSQL version, roles, grants, RLS, functions, indexes/constraints, migration ledger:** Run `PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql` and `scripts/db/pre_migration_collision_check.sql` against the confirmed staging target.
2. **All 13 Query 8 Triggers:**
   ```sql
   SELECT n.nspname AS schema_name, c.relname AS table_name, t.tgname AS trigger_name,
          t.tgenabled, pg_get_triggerdef(t.oid) AS trigger_def
   FROM pg_trigger t
   JOIN pg_class c ON c.oid = t.tgrelid
   JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE NOT t.tgisinternal AND n.nspname = 'public'
   ORDER BY c.relname, t.tgname;
   ```
3. **Provisioning `DATABASE_URL` (`nexus_api_login`) and `WORKER_DATABASE_URL` (`nexus_worker_login`)** after `0002` is applied in staging.

---

## 4. Section 5 — Proposed Migration Execution Plan (For Future Owner-Authorized Review)

| Step | Script | Classification | Notes |
|---|---|---|---|
| 0a | `PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql` | **Preflight-only (Read-Only)** | Run first; zero writes. |
| 0b | `scripts/db/pre_migration_collision_check.sql` | **Preflight-only (Read-Only)** | Verify no `agent_system` or `nexus_*` collisions. |
| 1 | `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` | **Repeatable** | Revokes `anon`/`authenticated`/`PUBLIC` DML, `REFERENCES`, `TRIGGER`, and `anon`/`PUBLIC` `SELECT` on the 5 financial tables. |
| 2 | `PHASE16_RLS_MIGRATION_DRAFT.sql` | **ONE-TIME (Do NOT auto-re-run)** | Must run **once** before `0005` and be recorded in a migration ledger (`schema_migrations`). Re-running after `0005` aborts on `p_nexus_*` policies. |
| 3 | `migrations/0001_milestone1_agent_system_core.sql` | **Repeatable (Idempotent)** | Creates `agent_system` schema, sequence, and 9 core tables. |
| 4 | `migrations/0002_milestone2_runtime_roles_and_rls.sql` | **Repeatable (Idempotent)** | Creates `nexus_api_role`, `nexus_worker_role`, `nexus_api_login`, `nexus_worker_login`, `current_actor_*()`, `read_user_profile_status`, and `FORCE RLS` policies. Set strong passwords on `nexus_api_login` & `nexus_worker_login` separately. |
| 5 | `migrations/0003_milestone3_readonly_data_gateway.sql` | **Repeatable (Idempotent)** | Creates `SECURITY INVOKER` `admin`-only raw functions and grants `SELECT` on the 5 `public` tables to `nexus_api_role, nexus_worker_role`. |
| 6 | `migrations/0004_phase18_2_public_function_hardening.sql` | **Repeatable (Idempotent)** | Hardens `PUBLIC`/`anon` `EXECUTE` on the 3 audited `public` functions while preserving `authenticated` RLS helpers and `rag_documents` trigger. |
| 7 | `migrations/0005_phase18_2_atlas_and_public_rls.sql` | **Repeatable (Idempotent)** | Adds `p_nexus_*` `SELECT` policies on the 5 `public` tables, `atlas_query_budgets`/`audit`, and `gw_get_merchant_analytics`/`gw_get_customer_segments`. |

### Rollback Dependency Order (Zero `CASCADE`)
1. `scripts/db/rollback_phase18_2_public_policies.sql`
2. `scripts/db/rollback_agent_system.sql`
3. `scripts/db/rollback_nexus_roles.sql`
4. `PHASE16_RLS_ROLLBACK_DRAFT.sql`
