# Phase 10 — Supabase Compatibility Assessment

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Assessment Mode:** Read-Only Inspection (No live Supabase connection, no migrations applied)
**Baseline Commit:** `bd3b586b3707460a9d9032b0c49fda39a418dc93` + local Milestone 1 implementation

---

## 1. Current Local Configuration Inspection

- **`.env` File Status:** `absent` in workspace root (`c:\Users\umesh\my projects\NEXUS agent`). Only `.env.example` is present with empty placeholders (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET`, `DATABASE_URL`, `AGENT_DB_SCHEMA="agent_system"`).
- **Supavisor / Driver Configuration (`src/config/settings.py`, `src/data_access/db.py`):**
  - `database_prepare_threshold: int | None = None` is configured in `Settings` and passed to `psycopg_pool.AsyncConnectionPool(..., kwargs={"autocommit": False, "prepare_threshold": settings.database_prepare_threshold})` in `src/data_access/db.py#L29-L36`.
  - Disabling prepared statements (`prepare_threshold=None`) is compatible with **Supavisor transaction-mode pooling** (port `6543`).

---

## 2. Assessment Across Required Questions

### 2.1 Support for Dedicated `agent_system` Schema & DB Privileges
- **Supported:** Supabase PostgreSQL natively supports custom schemas (`agent_system`), `BIGINT` sequences (`fencing_token_seq`), `JSONB`, `UUID`, `PL/pgSQL` functions, and triggers (`trg_audit_logs_append_only`).
- **Role Requirement:** Schema/DDL creation (`0001_milestone1_agent_system_core.sql`) requires the migration/owner connection (e.g., `postgres` / Supabase migration role). Runtime `nexus_api_role` and `nexus_worker_role` should receive only narrow `USAGE`, sequence `USAGE`, and table DML grants (no DDL ownership).

### 2.2 Coexistence with Existing FinSight `public` Schema
- **Safe Coexistence:** `migrations/0001_milestone1_agent_system_core.sql` creates objects exclusively inside `agent_system` and makes **zero** modifications or foreign-key constraints against `public.*`. Existing FinSight AI tables and RLS policies in `public` remain completely untouched.

### 2.3 Test Isolation & Separate Test/Production Configuration *(Remediated Locally)*
- **Local Safety Remediation Completed:**
  - `src/data_access/test_safety.py` adds `validate_safe_schema_name` (blocking `public`, `auth`, `storage`, and invalid identifiers), `render_milestone1_migration_sql`, and `validate_isolated_test_target`.
  - `PostgresDatabase`, `PostgresUnitOfWork` (`src/data_access/db.py`), and all 5 repositories (`src/data_access/postgres_repos.py`) now parameterize `settings.agent_db_schema` using `psycopg.sql.Identifier` instead of hardcoding `agent_system`.
  - `tests/phase10/test_milestone1_postgres_persistence.py` enforces `validate_isolated_test_target(...)` before any `DROP SCHEMA` cleanup, rejecting `environment="production"`, `schema="agent_system"`, `schema="public"`, missing `NEXUS_ALLOW_DESTRUCTIVE_TEST_CLEANUP=true`, blocked FinSight production hosts, production-labeled hosts/DBs, and unallowlisted hosts/DBs.

---

## 3. Exact Steps to Configure the Dedicated Supabase Staging/Test Project

1. Create a **dedicated Supabase Staging/Test Project** (separate from the production FinSight Supabase project).
2. Copy its Supavisor **Transaction Pooler** connection string (port `6543`, `sslmode=require`) and set **only** in your local/CI test environment (never committed):
   - `ENVIRONMENT=development`
   - `NEXUS_TEST_DATABASE_URL=<dedicated staging/test Supabase pooler DSN>`
   - `NEXUS_TEST_SCHEMA=agent_system_test`
   - `NEXUS_ALLOW_DESTRUCTIVE_TEST_CLEANUP=true`
   - `NEXUS_BLOCKED_PROD_HOSTS=<production FinSight Supabase host>`
   - `NEXUS_TEST_ALLOWED_HOSTS=<staging/test Supabase pooler host>`
   - `NEXUS_TEST_ALLOWED_DB_NAMES=postgres`
3. Verify connectivity and run `pytest -q tests/phase10` only after explicit approval to connect.

### 2.4 Required RLS & Database Grants (Milestone 2)
- `REVOKE ALL ON SCHEMA agent_system FROM PUBLIC, anon, authenticated;`
- Grant `nexus_api_role` and `nexus_worker_role` narrow `USAGE` on `agent_system`, `USAGE, SELECT` on `fencing_token_seq`, and table-specific DML (`INSERT`-only on `audit_logs`, `action_proposals`, `approval_decisions`, `verification_records`).
- Implement `agent_system.read_user_profile_status(p_user_id uuid)` as `SECURITY DEFINER` with `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`, and `GRANT EXECUTE` solely to `nexus_api_role` and `nexus_worker_role`.
- Enable RLS on `agent_system.*` tables and use parameterized `SELECT set_config('request.jwt.claims', ..., true)` inside `PostgresUnitOfWork` transactions.

---

## 3. Recommended Next Step

- **Do not** run Milestone 1 integration tests against production Supabase.
- Approve either:
  - **(A)** Using an isolated local PostgreSQL `nexus_test` DSN for Milestone 1 verification, **or**
  - **(B)** Using a dedicated **Supabase Test/Staging Project (or Branch)** after parameterizing `agent_db_schema` (`agent_system_test`) as a safety guard.
