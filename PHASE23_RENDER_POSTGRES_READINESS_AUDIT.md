# Phase 23 — Render PostgreSQL Runtime Readiness Audit

**Date:** 2026-12-24  
**Scope:** Audit of NEXUS backend PostgreSQL configuration, pooler safety, startup/shutdown lifecycle, readiness checks, Render service topology, and deployment/rollback plan.  
**Status:** Read-only audit (no Render env vars changed, no deployments triggered, `PERSISTENCE_BACKEND` remains `memory` locally).

---

## 1. Current Architecture

- **API Process (`src/main.py`):**
  - When `PERSISTENCE_BACKEND=postgres`, instantiates `PostgresDatabase(resolved_settings)` (`role="api"`, reading `DATABASE_URL`) and wires `PostgresAuditRepository`, `PostgresTaskRepository`, `PostgresDashboardRepository`, and `PostgresFraudCaseRepository`.
  - On `lifespan` startup, calls `await db.open()` and `await db.verify_non_privileged_runtime_role()` (failing closed if `current_user` is superuser, has `rolbypassrls`, or is `nexus_worker_login`/`nexus_worker_role`).
  - On shutdown, awaits all `background_tasks` and calls `await db.close()`.
- **Worker Process (`src/worker.py`):**
  - Standalone entrypoint `python -m src.worker` instantiates `PostgresDatabase(settings, role="worker")` (reading `WORKER_DATABASE_URL`), calls `verify_non_privileged_runtime_role()` (rejecting `nexus_api_login`/`nexus_api_role`), and polls `PostgresTaskRepository.claim_next_task(...)` with fencing tokens and `SIGINT`/`SIGTERM` graceful stop.

---

## 2. Verified Configuration & Security Invariants

1. **API/Worker Role Separation:**
   - `DATABASE_URL` is used exclusively by API (`role="api"` -> `nexus_api_login`).
   - `WORKER_DATABASE_URL` is used exclusively by Worker (`role="worker"` -> `nexus_worker_login`).
   - `PostgresDatabase.unit_of_work()` raises `PermissionError` if `is_worker=True` is requested on an `"api"` pool.
   - `Settings.validate_security_invariants()` requires `WORKER_DATABASE_URL` to be set and strictly distinct from `DATABASE_URL` when `environment in {"staging", "production"}`, `persistence_backend="postgres"`, and `task_execution_mode="worker"`.
2. **Timeouts & Pool Limits (`src/config/settings.py`):**
   - `database_connect_timeout_seconds = 5.0`
   - `database_statement_timeout_ms = 8000`
   - `database_lock_timeout_ms = 5000`
   - Aggregate connection budget enforced by `total_nexus_db_connections() <= nexus_max_total_db_connections` (`15` default).
3. **Secret Masking:** `database_url` and `worker_database_url` use Pydantic `SecretStr` and never appear in logs or `repr()`.

---

## 3. Missing Configuration & Identified Gaps

1. **Readiness Check (`/api/v1/ready` in `src/api/v1/health.py`):**
   - Currently checks only `bool(settings.database_url)` via `settings.integration_readiness()` — it **does not execute `await postgres_db.health_check()` (`SELECT 1`)** when `PERSISTENCE_BACKEND=postgres`.
   - **Impact:** Startup fails fast if PostgreSQL is down, but post-startup runtime DB outages still return HTTP `200` on `/api/v1/ready`.
2. **Supavisor Prepared Statement Threshold:**
   - `DATABASE_PREPARE_THRESHOLD` defaults to `None` in `Settings`; for Supabase Supavisor transaction pooler (port `6543`), **`DATABASE_PREPARE_THRESHOLD=0` must be set** on Render to prevent `DuplicatePreparedStatement` errors.
3. **Worker Gemini Wiring (`src/worker.py:239`):**
   - `_run_worker_main()` creates `NexusOrchestrator(permission_engine=...)` without passing `settings=settings`, so a separate worker process would not receive `GeminiLLMClient` if `TASK_EXECUTION_MODE=worker` is used.
4. **Repository Code Not Yet Pushed to `origin/main`:**
   - Render staging (`https://finsight-nexus-agent.onrender.com`) is still running pre-Phase 19 code (`v0.1.0` without Phase 19–22 changes).

---

## 4. Security Risks

- **Low (Mitigated by `FORCE RLS` & Role Separation):** Even if an API endpoint has a logic bug, `nexus_api_login` cannot bypass RLS, cannot claim worker tasks (`PermissionError`), and cannot `DELETE` from `agent_tasks` or `audit_logs`.
- **Medium (Operational):** Switching `PERSISTENCE_BACKEND=postgres` without setting `DATABASE_PREPARE_THRESHOLD=0` against port `6543` will cause intermittent prepared-statement errors under concurrency.
- **Low (Readiness):** `/api/v1/ready` not probing `SELECT 1` means Render health checks only detect DB unavailability on process startup unless `/api/v1/ready` is enhanced.

---

## 5. Required Render Environment Variables

| Variable | Required For | Purpose (Never Commit Secret Values) |
| :--- | :--- | :--- |
| `ENVIRONMENT` | Web (+ Worker) | `staging` or `production` |
| `PERSISTENCE_BACKEND` | Web (+ Worker) | `postgres` (after code deploy & readiness check) |
| `TASK_EXECUTION_MODE` | Web | `inline` (single service) or `worker` (if adding Render Background Worker) |
| `DATABASE_URL` | Web | `postgresql://nexus_api_login:<API_PW>@<POOLER_HOST>:6543/postgres?sslmode=require` |
| `WORKER_DATABASE_URL` | Worker (`worker` mode) | `postgresql://nexus_worker_login:<WORKER_PW>@<POOLER_HOST>:6543/postgres?sslmode=require` |
| `DATABASE_PREPARE_THRESHOLD` | Web (+ Worker) | `0` (required for Supavisor transaction pooler on port `6543`) |
| `CORS_ALLOWED_ORIGINS` | Web | `["https://finsight-ai-1054.ai.studio"]` |
| `SUPABASE_URL`, `SUPABASE_JWT_AUDIENCE`, `SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET` | Web | Existing Supabase JWT/Auth & `profiles` lookup |
| `GEMINI_API_KEY` | Web (+ Worker) | Gemini LLM integration (`gemini_configured: true`) |
| `FINSIGHT_RAG_API_URL`, `FINSIGHT_RAG_API_KEY` | Web | FinSight RAG integration (`finsight_rag_configured: true`) |

**Render Service Topology:**
- **Recommended initial rollout:** Single Render Web Service (`Dockerfile`, `TASK_EXECUTION_MODE=inline`, `PERSISTENCE_BACKEND=postgres`, `DATABASE_URL` using `nexus_api_login`).
- **Optional scale-up:** Add a second Render Background Worker service (`python -m src.worker`) with `TASK_EXECUTION_MODE=worker` and `WORKER_DATABASE_URL` (`nexus_worker_login`).

---

## 6. Safe Deployment Sequence

1. *(Recommended pre-deploy code polish, upon approval)*: Add live `postgres_db.health_check()` probe to `/api/v1/ready` when `persistence_backend == "postgres"`, and pass `settings=settings` to `NexusOrchestrator` in `src/worker.py`.
2. Commit and push verified backend changes (Phases 19–22) to `origin/main` (only with explicit user approval).
3. Set Render environment variables (`DATABASE_URL`, `DATABASE_PREPARE_THRESHOLD=0`, `GEMINI_API_KEY`, `FINSIGHT_RAG_*`, `CORS_ALLOWED_ORIGINS`, `PERSISTENCE_BACKEND=postgres`, `TASK_EXECUTION_MODE=inline`).
4. Trigger Render deploy and verify:
   - `GET /api/v1/health` -> `200`
   - `GET /api/v1/ready` -> `200` with `database_configured: true`
   - `GET /openapi.json` -> includes `/api/v1/agent/dashboards/*`, `/api/v1/agent/fraud-cases/*`, and `CUST*` `customer_id`
   - Authenticated `POST /api/v1/agent/tasks` + `GET /api/v1/agent/tasks/{id}/result`

---

## 7. Rollback Plan

1. **Immediate Runtime Rollback (Zero Code Change):** Set `PERSISTENCE_BACKEND=memory` and `TASK_EXECUTION_MODE=inline` in Render Environment Variables and restart the service.
2. **Code Rollback:** Re-deploy the previous known-good Render commit if an application regression occurs. (No Supabase schema rollback is needed because `0001`, `0002`, `0006`, `0007`, `0008` are backward-compatible and isolated in `agent_system`.)

---

## 8. Final Verdict

- **PASS WITH CONDITIONS -> CODE IMPROVEMENTS COMPLETE (Ready to Commit/Push & Configure Render):**
  - Core PostgreSQL security, `nexus_api_login`/`nexus_worker_login` separation, `FORCE RLS`, fencing tokens, and startup verification are **verified and solid**.
  - **Phase 23.1 Fixes Applied:**
    1. `src/api/v1/health.py`: `/api/v1/ready` now executes `await postgres_db.health_check()` (`SELECT 1`) when `persistence_backend == "postgres"`, returning HTTP `503` (`status="degraded"`, `database_reachable=False`) on DB outage without leaking credentials, while preserving HTTP `200` in `memory` mode.
    2. `src/worker.py`: `_run_worker_main()` now passes `settings=settings` into `NexusOrchestrator`.
    3. Added `tests/phase23/test_phase23_1_readiness_and_worker.py` (5 unit tests passing).
  - **Remaining Steps (Requires User Approval):**
    1. Commit and push local Phases 19–23.1 changes to `origin/main` and deploy to Render.
    2. Set `DATABASE_PREPARE_THRESHOLD=0` alongside `DATABASE_URL` (`nexus_api_login`) and `PERSISTENCE_BACKEND=postgres` in Render.
