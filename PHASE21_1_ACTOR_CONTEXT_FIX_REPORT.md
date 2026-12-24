# Phase 21.1 — PostgreSQL Repository Actor Context Fix Report

**Date:** 2026-12-23  
**Objective:** Resolve missing transaction-local actor-context propagation in `PostgresTaskRepository` and `PostgresAuditRepository` before enabling `PERSISTENCE_BACKEND=postgres` on Render.

---

## 1. Root Cause Resolved

`PostgresTaskRepository` and `PostgresAuditRepository` in `src/data_access/postgres_repos.py` previously opened `self._db.unit_of_work()` without passing `actor_user_id`, `actor_role`, `actor_scope`, `actor_customer_id`, or `is_worker`, leaving `agent_system.current_actor_*()` as `NULL`/`false` under `FORCE ROW LEVEL SECURITY` (`0002` + `0008`).

---

## 2. Changes Implemented

- **`src/data_access/db.py`:**
  - Added read-only `PostgresDatabase.role` property (`"api"` or `"worker"`).
  - Enforced fail-closed check in `PostgresDatabase.unit_of_work()`: raises `PermissionError` if `is_worker=True` is requested on an `"api"` pool.
- **`src/data_access/postgres_repos.py`:**
  - `PostgresTaskRepository.create_task`, `get_task`, and `update_task`: normalize `owner_role`/`actor_role` via `normalize_profile_role(...)` (preserving `RISK_FRAUD_ANALYST` -> `risk_analyst`) and propagate `actor_user_id`, `actor_role`, `actor_scope`, `actor_customer_id`, and `is_worker=(self._db.role == "worker")`.
  - Worker-only methods (`claim_next_task`, `complete_task_with_fencing`, `reconcile_pending_outbox`, `mark_outbox_published`, `record_outbox_failure`): pass `is_worker=True` (rejected by `db.unit_of_work()` if called on an API pool).
  - `PostgresAuditRepository.append_event` and `query_events`: propagate `actor_user_id`, `actor_role`, and `is_worker=(self._db.role == "worker")`.
- **`tests/phase21/test_phase21_1_actor_context.py`:**
  - Added 6 regression tests covering API task create/get, `RISK_FRAUD_ANALYST` normalization, API worker-impersonation denial, worker execution context, audit repository writes/queries, invalid role rejection, rollback on exception, and pooled connection reuse isolation.
- **`PHASE21_RUNTIME_DATABASE_AUDIT.md`:**
  - Updated with the Phase 21.1 resolution.

---

## 3. Remaining Live PostgreSQL Validation Requirement

- All Phase 21.1 tests used mocked async connections/pools; **no live Supabase connection was made**.
- Before switching Render to `PERSISTENCE_BACKEND=postgres`, execute a live staging smoke test against Supabase using `nexus_api_login` and `nexus_worker_login` to confirm end-to-end `FORCE ROW LEVEL SECURITY` behavior on `agent_system.agent_tasks` and `agent_system.audit_logs`.
