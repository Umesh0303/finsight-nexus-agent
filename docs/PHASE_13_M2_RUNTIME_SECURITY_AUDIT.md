# Phase 13 — M2 Runtime Identity & Database Security Audit

**M2 Local Status:** **PASS (Prepared & Offline Verified)**
**M2 Live Database Status:** **BLOCKED / NOT APPLIED** (Requires owner approval for role creation, RLS deployment, and RPC deployment)

---

## 1. Local Improvements Implemented
- **Prepared M2 SQL Migration (Review-Only, Not Executed):** `migrations/0002_milestone2_runtime_roles_and_rls.sql`
  - Defines least-privilege `NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT` runtime roles (`nexus_api_role`, `nexus_worker_role`).
  - Revokes all `agent_system` schema, table, sequence, and function privileges from `PUBLIC`, `anon`, and `authenticated`.
  - Enables and **FORCES** Row-Level Security on all 9 `agent_system` tables (`agent_tasks`, `task_execution_states`, `task_outbox`, `action_proposals`, `approval_requests`, `approval_decisions`, `action_executions`, `verification_records`, `audit_logs`).
  - Adds transaction-local identity helpers (`current_actor_user_id()`, `current_actor_role()`, `current_actor_scope()`, `current_actor_is_worker()`) using `SET search_path = ''`.
  - Adds `SECURITY DEFINER` function `agent_system.read_user_profile_status(UUID)` with `SET search_path = ''` and explicit `EXECUTE` grants restricted to `nexus_api_role` and `nexus_worker_role`.
- **Transaction-Local Identity Propagation (`src/data_access/db.py`):**
  - Added `PostgresUnitOfWork.set_actor_context(...)` using parameterized `set_config(..., %s, true)` (`is_local=true` for Supavisor transaction-pooler safety).
  - Added optional `actor_user_id`, `actor_role`, `actor_scope`, `is_worker` parameters to `PostgresDatabase.unit_of_work(...)`.
  - Added `PostgresDatabase.verify_non_privileged_runtime_role()` rejecting `postgres` and `supabase_admin`.

## 2. Independent Security Audit Findings
- Zero Critical or High local findings remain.
- `public` schema (FinSight-owned) is completely untouched by `0002_milestone2_runtime_roles_and_rls.sql`.
- `agent_system` is never exposed via PostgREST.
- Customer-scope assignment resolver for non-admin customer-scoped queries remains a live M2/RLS dependency (currently fails closed).
