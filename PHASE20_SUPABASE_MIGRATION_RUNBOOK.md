# Phase 20 — Supabase Migration Execution Runbook

This runbook governs the manual initialization of the `agent_system` PostgreSQL schema inside the existing FinSight AI Supabase project.
It preserves `public.profiles`, `public.fraud_alerts`, and all existing FinSight tables untouched.

---

## 1. Prerequisites

Before running any SQL:

1. **Supabase Role:** You must be signed into the Supabase Dashboard SQL Editor as the database owner (`postgres` or equivalent role with `CREATEROLE` and schema creation privileges).
2. **PostgreSQL Version:** PostgreSQL 13+ (built-in `UUID` and `JSONB` types; no extra extensions required).
3. **Existing FinSight Objects:**
   - `public.profiles` must exist with columns `id` (`uuid`), `role` (enum/text), `account_status` (enum/text), and `customer_id` (`text`).
   - `public.fraud_alerts` must exist.
4. **Backup:** Confirm a recent Supabase point-in-time recovery (PITR) or manual database backup is available before making schema changes.
5. **Local Files Verified:**
   - `phase20_supabase_preflight.sql`
   - `migrations/0001_milestone1_agent_system_core.sql`
   - `migrations/0002_milestone2_runtime_roles_and_rls.sql`
   - `migrations/0006_phase18_agent_tasks_customer_id_text.sql`
   - `migrations/0007_phase19_agent_cases_and_dashboards.sql`
   - `migrations/0008_phase20_risk_analyst_agent_tasks_rls.sql`
   - `phase20_supabase_postflight.sql`

---

## 2. Exact Migration Execution Order

Execute in this exact order (each file is wrapped in `BEGIN; ... COMMIT;`):

1. `migrations/0001_milestone1_agent_system_core.sql`
2. `migrations/0002_milestone2_runtime_roles_and_rls.sql`
3. *(Manual Security Step)* Assign passwords to `nexus_api_login` and `nexus_worker_login` in SQL Editor (never commit passwords).
4. `migrations/0006_phase18_agent_tasks_customer_id_text.sql`
5. `migrations/0007_phase19_agent_cases_and_dashboards.sql`
6. `migrations/0008_phase20_risk_analyst_agent_tasks_rls.sql`

> **Note:** Migrations `0003`, `0004`, and `0005` govern `public` financial-table live-read access and are **not** part of this `agent_system` initialization. Do not execute `0003`–`0005` under this runbook.

---

## 3. Preflight SQL (Run Before Migrations)

1. Open Supabase Dashboard → **SQL Editor**.
2. Paste and run the full contents of `phase20_supabase_preflight.sql` (read-only).
3. Verify the results:
   - Query 1: `postgres_version` is 13+ and `executing_role` is `postgres`.
   - Query 2: `public.profiles` shows `id`, `role`, `account_status`, `customer_id`; `public.fraud_alerts` exists.
   - Query 3 & 4: `agent_system` does not exist yet (or if partially present, inspect which tables exist before proceeding).
   - Query 5: `nexus_api_role`, `nexus_worker_role`, `nexus_api_login`, `nexus_worker_login` do not exist yet.
   - Query 6: `anon` and `authenticated` roles exist.

---

## 4. Individual Migration Execution Instructions

Run each migration one at a time in the Supabase SQL Editor and confirm `Success` before moving to the next:

1. **Run `migrations/0001_milestone1_agent_system_core.sql`**
   - Creates `agent_system` schema, `fencing_token_seq`, 9 core tables (`agent_tasks`, `task_execution_states`, `task_outbox`, `action_proposals`, `approval_requests`, `approval_decisions`, `action_executions`, `verification_records`, `audit_logs`), `prevent_audit_mutation()` trigger, and revokes `PUBLIC`/`anon`/`authenticated`.
2. **Run `migrations/0002_milestone2_runtime_roles_and_rls.sql`**
   - Creates `nexus_api_role`, `nexus_worker_role`, `nexus_api_login`, `nexus_worker_login`.
   - Grants narrow `agent_system` privileges, creates transaction-local identity helpers (`current_actor_*`) and `read_user_profile_status(UUID)`, and enables + forces RLS on all 9 tables.
3. **Assign Login-Role Passwords (Securely)**
   - In the Supabase SQL Editor (do **not** save in Git, `.env.example`, or logs), run:
     ```sql
     ALTER ROLE nexus_api_login WITH PASSWORD '<STRONG_RANDOM_API_PASSWORD>';
     ALTER ROLE nexus_worker_login WITH PASSWORD '<STRONG_RANDOM_WORKER_PASSWORD>';
     ```
   - Use two **different** strong random passwords (e.g., 32+ characters).
   - Store the resulting connection strings directly in Render Environment Variables:
     - `DATABASE_URL` → `postgresql://nexus_api_login:<API_PW>@<SUPABASE_POOLER_HOST>:6543/postgres?sslmode=require`
     - `WORKER_DATABASE_URL` → `postgresql://nexus_worker_login:<WORKER_PW>@<SUPABASE_POOLER_HOST>:6543/postgres?sslmode=require`
4. **Run `migrations/0006_phase18_agent_tasks_customer_id_text.sql`**
   - Widens `agent_system.agent_tasks.customer_id` from `UUID` to `TEXT` (idempotent; preserves any UUID values).
5. **Run `migrations/0007_phase19_agent_cases_and_dashboards.sql`**
   - Creates `fraud_investigation_cases`, `fraud_case_evidence`, `customer_verification_records`, `fraud_case_reviews`, and `agent_dashboard_results` with indexes, `ENABLE` + `FORCE ROW LEVEL SECURITY`, fail-closed RLS policies, `PUBLIC`/`anon`/`authenticated` revokes, and narrow `nexus_api_role`/`nexus_worker_role` grants.
6. **Run `migrations/0008_phase20_risk_analyst_agent_tasks_rls.sql`**
   - Updates `p_agent_tasks_select`, `p_agent_tasks_insert`, and `p_agent_tasks_update` so `risk_analyst` can create, read, and update its own tasks (`owner_user_id = current_actor_user_id() AND owner_role = current_actor_role()`).

---

## 5. Post-Migration Verification SQL & Expected Results

Run `phase20_supabase_postflight.sql` (read-only) in the Supabase SQL Editor and confirm every query matches:

- **Query 1 (`schemata`):** 1 row (`agent_system`).
- **Query 2 (14 tables + RLS):** Exactly **14** tables in `agent_system`, all with `rls_enabled = true` and `rls_forced = true`.
- **Query 3 (`agent_tasks.customer_id`):** `data_type = 'text'`, `is_nullable = 'YES'`.
- **Query 4 (Roles):** All 4 `nexus_*` roles exist with `rolsuper = false` and `rolbypassrls = false`; `nexus_api_login` is a member of `nexus_api_role`; `nexus_worker_login` is a member of `nexus_worker_role`.
- **Query 5 (`PUBLIC`/`anon`/`authenticated` grants):** **0 rows** returned.
- **Query 6 (Runtime grants):** `nexus_api_role` and `nexus_worker_role` have narrow `SELECT`/`INSERT`/`UPDATE` grants matching `0002` and `0007` (no `DELETE` or `TRUNCATE`).
- **Query 7 (RLS policies):** All policies present, including `p_agent_tasks_*` (with `'risk_analyst'`), `p_fraud_*`, and `p_agent_dashboards_all`.
- **Query 8 (Functions):** `current_actor_user_id`, `current_actor_role`, `current_actor_scope`, `current_actor_is_worker`, `read_user_profile_status` (`security_definer = true`), and `prevent_audit_mutation`.
- **Query 9 (Indexes):** All `idx_*` indexes from `0001` and `0007` present.

---

## 6. Recovery Instructions if a Migration Fails

- Every migration (`0001`, `0002`, `0006`, `0007`, `0008`) runs inside `BEGIN; ... COMMIT;`. If an error occurs mid-script, PostgreSQL rolls back that migration automatically.
- **Do not blindly run rollback scripts** if production data has already been written:
  - `migrations/rollback_0008_phase20_risk_analyst_agent_tasks_rls.sql` safely restores `0002`'s `agent_tasks` RLS policies without dropping data.
  - `migrations/rollback_0007_phase19_agent_cases_and_dashboards.sql` executes `DROP TABLE IF EXISTS` on the 5 Phase 19 tables and **destroys any rows in those 5 tables** — only use it if `0007` must be removed before any case/dashboard data exists.
  - `0001`, `0002`, and `0006` have no rollback scripts; if `0001`/`0002` fail, fix the reported permission/role error and re-run (both are idempotent).

---

## 7. Explicit Stop Conditions

**STOP immediately and do not proceed if any of the following occur:**
1. Preflight Query 2 shows `public.profiles` is missing `id`, `role`, `account_status`, or `customer_id`.
2. Executing role lacks `CREATEROLE` or fails to create `nexus_api_role`/`nexus_worker_role`.
3. Postflight Query 4 shows `rolsuper = true` or `rolbypassrls = true` on any `nexus_*` role.
4. Postflight Query 5 returns **any row** (indicating `PUBLIC`, `anon`, or `authenticated` retains privileges on `agent_system`).
5. Postflight Query 2 shows any table with `rls_enabled = false` or `rls_forced = false`.
