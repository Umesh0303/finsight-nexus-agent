# Phase 10 Milestone 1 — Independent Audit & Blocker Report

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Audit Status:** **BLOCKED AT MILESTONE 1 VERIFICATION GATE**
**Baseline Commit:** `bd3b586b3707460a9d9032b0c49fda39a418dc93`

---

## 1. Independent Code & Schema Audit

Inspected `src/data_access/db.py`, `src/data_access/postgres_repos.py`, `migrations/0001_milestone1_agent_system_core.sql`, `src/main.py`, `src/api/dependencies.py`, and `tests/phase10/test_milestone1_postgres_persistence.py`:

- **Positive Findings:**
  - `PostgresDatabase` configures `autocommit=False` and `prepare_threshold=None` for Supavisor transaction-mode compatibility.
  - `PostgresUnitOfWork` commits on clean exit, rolls back on exception, and allocates monotonic `BIGINT` tokens from `agent_system.fencing_token_seq`.
  - `PostgresTaskRepository` atomically inserts `agent_tasks`, `task_execution_states`, and `task_outbox`, claims via `FOR UPDATE OF s SKIP LOCKED`, dead-letters at `10` outbox attempts, and rejects stale tokens via `StaleFencingTokenError`.
  - Zero raw user JWTs are stored in `agent_system`; `is_mock = TRUE`, `execution_mode = 'mock_adapter'`, and `trg_audit_logs_append_only` are enforced at the DB level.
- **`MED-M1-01` (Resolved):**
  - `PostgresExecutionRepository.save` (`src/data_access/postgres_repos.py`) now uses `RETURNING execution_id` and raises `StaleFencingTokenError` when `ON CONFLICT (action_id) DO UPDATE ... WHERE fencing_token < EXCLUDED.fencing_token` rejects a stale token.
- **Schema Parameterization & Test Isolation (Resolved Locally):**
  - Removed all hardcoded `agent_system.` SQL references in `src/data_access/db.py` and `src/data_access/postgres_repos.py` in favor of `psycopg.sql.Identifier(self._db.schema)` validated by `validate_safe_schema_name`.
  - Added `src/data_access/test_safety.py` (`validate_isolated_test_target` + `render_milestone1_migration_sql`) and regression tests (`356 passed, 3 skipped`; Ruff clean; Mypy clean across 100 source files).

---

## 2. Mandatory Stop Condition Triggered (Missing Local Test Infrastructure)

Per Part 3 and Part 4 of the Phase 10 Master Execution Plan, **Milestone 1 cannot be marked complete while real PostgreSQL integration tests remain skipped**:

1. **PostgreSQL Test Credentials Missing:**
   - Local PostgreSQL 18 is running on `127.0.0.1:5432`, but `psql -h 127.0.0.1 -p 5432 -U postgres -w` failed with `fe_sendauth: no password supplied`.
   - `NEXUS_TEST_DATABASE_URL` is not set, causing the 3 live PostgreSQL integration tests in `tests/phase10/test_milestone1_postgres_persistence.py` to skip (`3 passed, 3 skipped`).
2. **Redis Unavailable Locally (Upcoming Milestone 3 Blocker):**
   - Neither `redis-server`, `memurai`, nor `docker` is installed on the host, so Milestone 3 live Redis integration tests will also require a `NEXUS_TEST_REDIS_URL` or local Redis installation.

---

## 3. Required User Intervention to Unblock

1. Configure the dedicated **Supabase Staging/Test Project** (`NEXUS_TEST_DATABASE_URL`, `NEXUS_TEST_SCHEMA=agent_system_test`, `NEXUS_ALLOW_DESTRUCTIVE_TEST_CLEANUP=true`, `NEXUS_BLOCKED_PROD_HOSTS`, `NEXUS_TEST_ALLOWED_HOSTS`, `NEXUS_TEST_ALLOWED_DB_NAMES`) per `docs/PHASE_10_SUPABASE_COMPATIBILITY_ASSESSMENT.md` §3 — never production Supabase.
2. Optionally provide `NEXUS_TEST_REDIS_URL` or install Redis/Docker prior to Milestone 3.
3. Provide explicit approval before connecting to run the 3 live PostgreSQL integration tests.
