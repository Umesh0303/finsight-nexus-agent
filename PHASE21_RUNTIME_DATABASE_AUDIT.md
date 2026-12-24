# Phase 21 — Secure Runtime Database Connection Audit

**Date:** 2026-12-23  
**Scope:** Local security and runtime database connection audit of the NEXUS backend (`src/data_access/db.py`, `src/data_access/postgres_repos.py`, `src/data_access/phase19_postgres_repos.py`, `src/data_access/supabase_repo.py`, `src/identity/resolver.py`, `src/worker.py`, `src/config/settings.py`).  
**Status:** Read-only audit + targeted local fix (`src/worker.py`) + targeted unit tests (`tests/phase21/test_phase21_runtime_db_audit.py`). No live Supabase connection or deployment was performed.

---

## 1. Connection Architecture

- **`PostgresDatabase` (`src/data_access/db.py`)** manages an `AsyncConnectionPool` (`psycopg_pool`) with `autocommit=False`, configurable `statement_timeout` (`8000ms` default) and `lock_timeout` (`5000ms` default), and Supavisor transaction-pooler compatibility (`database_prepare_threshold`).
- **API Process (`src/main.py`):** Instantiates `PostgresDatabase(resolved_settings)` (`role="api"`) using `SETTINGS.database_url` (`nexus_api_login`).
- **Worker Process (`src/worker.py`):** Instantiates `PostgresDatabase(settings, role="worker")` using `SETTINGS.worker_database_url` (`nexus_worker_login`).

---

## 2. API / Worker Role Separation

- **`Settings.validate_security_invariants()` (`src/config/settings.py`):**
  - When `environment in {"staging", "production"}` and `persistence_backend == "postgres"` and `task_execution_mode == "worker"`, requires `worker_database_url` to be non-empty and **strictly different** from `database_url`.
- **`PostgresDatabase.verify_non_privileged_runtime_role()` (`src/data_access/db.py`):**
  - Executed during API lifespan startup (`src/main.py`) and worker startup (`src/worker.py`).
  - Fails closed if `current_user` is superuser, has `rolbypassrls`, or if the API connects as `nexus_worker_login` / `nexus_worker_role`, or if the worker connects as `nexus_api_login` / `nexus_api_role`.

---

## 3. Transaction Context Lifecycle & Pool Safety

- **`PostgresUnitOfWork.set_actor_context()` (`src/data_access/db.py:229-271`):**
  - Validates `actor_role` against `{"admin", "business_analyst", "risk_analyst", "customer", "unassigned"}` (rejecting arbitrary roles like `superuser` or `service_role` with `ValueError`).
  - Calls `set_config('nexus.actor_user_id', %s, true)`, `set_config('nexus.actor_role', %s, true)`, `set_config('nexus.actor_scope', %s, true)`, `set_config('nexus.actor_customer_id', %s, true)`, `set_config('nexus.is_worker', %s, true)`, and `set_config('request.jwt.claim*', ..., true)` with **`is_local = true`**.
  - Because `is_local = true` binds settings to the active PostgreSQL transaction, `await conn.commit()` or `await conn.rollback()` at the exit of `unit_of_work()` **automatically clears** all actor context before the connection returns to the pool.
  - Pooled connections cannot leak one user's actor context into another request.

---

## 4. Authorization, Identity Propagation & Findings

### Verified Controls
- **Server-Derived Roles:** Client-supplied roles in headers or task metadata are never trusted; roles are resolved from `public.profiles` via `SupabaseProfileStore` (API) and `agent_system.read_user_profile_status(UUID)` (worker).
- **`RISK_ANALYST` / `RISK_FRAUD_ANALYST` Normalization:** Fixed `src/worker.py:107` to use `normalize_profile_role(profile.role)` (matching `src/identity/resolver.py` and `src/data_access/supabase_repo.py`).
- **Customer ID `TEXT` Preservation:** `PostgresTaskRepository` (`str(customer_id)`), `PostgresFraudCaseRepository` (`case.customer_id`), and `agent_tasks` / `fraud_investigation_cases` (`TEXT`) preserve canonical `CUST0000xxxx` and UUID strings.
- **Fail-Closed Errors & Secret Masking:** `database_url` and `worker_database_url` use Pydantic `SecretStr` and are masked in `repr()`/`str()` and logs; PostgreSQL errors roll back transactions and raise `AppError`/domain errors without falling back to unrestricted access.

### Audit Finding Resolution (Phase 21.1)
- **Resolved:** `PostgresTaskRepository` and `PostgresAuditRepository` in `src/data_access/postgres_repos.py` now propagate `actor_user_id`, normalized `actor_role`, `actor_scope`, `actor_customer_id`, and `is_worker` to `self._db.unit_of_work(...)`.
- **Fail-Closed Guard:** `PostgresDatabase.unit_of_work()` in `src/data_access/db.py` now raises `PermissionError` if `is_worker=True` is requested on an `api` database pool.

---

## 5. Test Results

- `tests/phase21/test_phase21_runtime_db_audit.py` + `tests/phase20` + `tests/phase19` + `tests/phase18` + `tests/security`:
  - Verified transaction-local `set_config(..., true)`, pool reuse isolation, arbitrary role rejection + rollback, `SecretStr` masking, and `RISK_FRAUD_ANALYST` worker normalization.
- `ruff check src tests`, `mypy src`, and `git diff --check` executed after edits.

---

## 6. Remaining Blockers & Live PostgreSQL Test Requirement

1. **Live PostgreSQL Connection Test Required:** A live integration test against the actual Supabase pooler using `nexus_api_login` and `nexus_worker_login` is still required once Render environment variables are configured, specifically to verify `PostgresTaskRepository` and `PostgresAuditRepository` under `FORCE ROW LEVEL SECURITY`.
2. **Pass `actor_user_id`/`actor_role`/`is_worker` in `src/data_access/postgres_repos.py`:** Should be addressed before switching Render from `PERSISTENCE_BACKEND=memory` to `PERSISTENCE_BACKEND=postgres`.

---

## 7. Exact Safe Render Configuration Instructions

Configure these environment variables in the Render dashboard for `finsight-nexus-agent` (never commit secrets to Git):

| Variable | Value / Guidance |
| :--- | :--- |
| `ENVIRONMENT` | `staging` |
| `PERSISTENCE_BACKEND` | `postgres` (after `postgres_repos.py` `unit_of_work` actor context is wired; keep `memory` until verified) |
| `TASK_EXECUTION_MODE` | `inline` (or `worker` if running a separate Render Background Worker service running `python -m src.worker`) |
| `DATABASE_URL` | `postgresql://nexus_api_login:<API_PASSWORD>@<SUPABASE_POOLER_HOST>:6543/postgres?sslmode=require` |
| `WORKER_DATABASE_URL` | `postgresql://nexus_worker_login:<WORKER_PASSWORD>@<SUPABASE_POOLER_HOST>:6543/postgres?sslmode=require` (required if `TASK_EXECUTION_MODE=worker`) |
| `DATABASE_PREPARE_THRESHOLD` | `0` (recommended for Supavisor transaction pooler on port `6543`) |
| `CORS_ALLOWED_ORIGINS` | `["https://finsight-ai-1054.ai.studio"]` |
| `GEMINI_API_KEY` | Your Gemini API key |
| `FINSIGHT_RAG_API_URL` | FinSight RAG service URL |
| `FINSIGHT_RAG_API_KEY` | FinSight RAG API key |
