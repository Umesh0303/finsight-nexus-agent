# Phase 10 — Milestone 1 Final Pre-Migration Readiness Checklist

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Target Migration:** `migrations/0001_milestone1_agent_system_core.sql`
**Mode:** Read-Only Pre-Migration Readiness Check (No Migrations Executed)

---

## 1. Local Migration Validation (`migrations/0001_milestone1_agent_system_core.sql`)

| Prerequisite | Status | Evidence |
|---|---|---|
| `BEGIN;` and `COMMIT;` placement | **PASS** | `BEGIN;` at line 5, `COMMIT;` at line 221; all DDL/DML-lockdown statements are inside the single transaction. |
| PostgreSQL 17 statement validity | **PASS** | All `CREATE SCHEMA`, `CREATE SEQUENCE`, `CREATE TABLE`, `CREATE INDEX`, `CREATE OR REPLACE FUNCTION`, `TRIGGER`, `REVOKE`, and `DO $$ ... $$` statements use valid PostgreSQL 17 syntax. |
| Exclusive `agent_system` schema targeting | **PASS** | Every object is created inside `agent_system`; zero statements reference or alter `public.*`, `auth.*`, or `storage.*`. |
| Schema, table, sequence & function revocations | **PASS** | `REVOKE ALL` from `PUBLIC`, plus conditional `DO $$ ... $$` revocations for `anon` and `authenticated`; `prevent_audit_mutation()` sets `SET search_path = ''`. |
| Repository-to-schema alignment | **PASS** | Matches `PostgresDatabase`, `PostgresUnitOfWork`, and all 5 repositories in `src/data_access/postgres_repos.py` (362 non-destructive tests pass). |
| Test-schema rendering compatibility | **PASS** | `render_milestone1_migration_sql` (`src/data_access/test_safety.py`) strips outer `BEGIN;`/`COMMIT;` for `PostgresUnitOfWork` and isolates schema names. |
| Application persistence disabled | **PASS** | `Settings().persistence_backend == "memory"` (`NEXUS_TEST_DATABASE_URL` remains unset). |

---

## 2. Supabase Configuration (Read-Only Inspection)

| Prerequisite | Status | Observed Value / Notes |
|---|---|---|
| Current database name | **PASS** | `postgres` |
| Current database user | **PASS** | `postgres` (migration/owner role; **not** for runtime use) |
| PostgreSQL version | **PASS** | `PostgreSQL 17.11 on aarch64-unknown-linux-gnu, compiled by gcc (GCC) 15.2.0, 64-bit` |
| Current default schema | **PASS** | `public` |
| `agent_system` pre-existence check | **PASS** | `agent_system_exists: False` (clean target; no pre-existing schema collision) |
| `anon` and `authenticated` roles present | **PASS** | `['anon', 'authenticated']` both exist and will be revoked by the migration's `DO $$ ... $$` block |
| Supavisor pooler compatibility | **PASS** | `Settings().database_prepare_threshold is None` (`prepare_threshold=None`) |
| PostgREST exposed schemas (`pgrst.db_schemas`) | **MANUAL ACTION REQUIRED** | `current_setting('pgrst.db_schemas', true)` returned `None` and `authenticator` `rolconfig` only showed `session_preload_libraries`, `statement_timeout=8s`, `lock_timeout=8s`. Confirm in **Supabase Dashboard -> Project Settings -> Data API / Exposed Schemas** that `agent_system` is **NOT** exposed. |

---

## 3. Backup & Shared-Database Protection Requirement

| Prerequisite | Status | Required Action |
|---|---|---|
| Pre-migration Supabase backup / snapshot | **MANUAL ACTION REQUIRED** | **Do not execute the migration yet.** In the Supabase Dashboard (**Database -> Backups**), verify a current backup exists or create a manual backup/snapshot before approving migration execution. |
| Schema-scoped export (`pg_dump --schema=agent_system`) | **MANUAL ACTION REQUIRED** | Because FinSight (`public`) and NEXUS (`agent_system`) share one Supabase project (`ADR-09`), project-wide PITR would roll back FinSight data too. Use `pg_dump --schema=agent_system` for independent NEXUS backups once populated. |
| Destructive test DB isolation (`NEXUS_TEST_DATABASE_URL`) | **PASS** | `NEXUS_TEST_DATABASE_URL` is unset; destructive `tests/phase10` tests must **never** target the shared FinSight Supabase project. |

---

## 4. Milestone 2 Prerequisites (Required Before Enabling `PERSISTENCE_BACKEND="postgres"`)

| Prerequisite | Status | Notes |
|---|---|---|
| `nexus_api_role` & `nexus_worker_role` creation | **MANUAL ACTION REQUIRED** | Deferred to Milestone 2; current `.env` uses `postgres` only for migration/verification. |
| Least-privilege schema/table/sequence grants | **MANUAL ACTION REQUIRED** | Deferred to Milestone 2 (`USAGE`, sequence `USAGE, SELECT`, narrow table DML; `INSERT`-only on `audit_logs`, `action_proposals`, `approval_decisions`, `verification_records`). |
| Row Level Security (RLS) policies | **MANUAL ACTION REQUIRED** | Deferred to Milestone 2 on all `agent_system.*` tables. |
| Secure profile-status access (`read_user_profile_status`) | **MANUAL ACTION REQUIRED** | Deferred to Milestone 2 (`SECURITY DEFINER`, `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`). |
| Worker identity revalidation & `set_config` claims | **MANUAL ACTION REQUIRED** | Deferred to Milestone 2. |
| Runtime database permission tests | **MANUAL ACTION REQUIRED** | Deferred to Milestone 2 against least-privilege roles. |

---

## 5. Final Recommendation

- **Milestone 1 DDL Readiness:** All automated local and read-only Supabase metadata checks **PASS**.
- **Migration Execution Status:** **HOLD FOR MANUAL CONFIRMATION.**
- **Before Approving Execution, Confirm:**
  1. A Supabase database backup/snapshot is available.
  2. `agent_system` is **not** listed in Supabase Dashboard Exposed Schemas (`pgrst.db_schemas`).
  3. You explicitly authorize executing `migrations/0001_milestone1_agent_system_core.sql` inside `BEGIN; ... COMMIT;` while keeping `PERSISTENCE_BACKEND="memory"` until Milestone 2.
