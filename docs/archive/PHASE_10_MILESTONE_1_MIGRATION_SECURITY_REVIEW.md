# Phase 10 — Milestone 1 PostgreSQL Migration Independent Security Review

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Target Migration:** `migrations/0001_milestone1_agent_system_core.sql`
**Review Mode:** Read-Only Independent Security, SQL, Data Model & Supabase Compatibility Review
**Final Verdict:** **APPROVED WITH CONDITIONS**

---

## 1. Executive Summary

`migrations/0001_milestone1_agent_system_core.sql` defines the dedicated `agent_system` PostgreSQL schema, `fencing_token_seq` sequence, nine core persistence tables, indexes, and the `trg_audit_logs_append_only` immutability trigger. Cross-checking every statement against `src/data_access/db.py`, `src/data_access/postgres_repos.py`, `src/data_access/test_safety.py`, and `src/config/settings.py` confirms complete schema-to-repository alignment and strict isolation from the existing FinSight `public` schema.

There are **0 Critical** and **0 High** defects blocking the Milestone 1 DDL itself, **provided** the conditions below are met (single-transaction execution, backup, keeping `agent_system` unexposed to PostgREST, and keeping `PERSISTENCE_BACKEND="memory"` until Milestone 2 least-privilege roles and RLS are applied).

---

## 2. SQL Security Findings

1. **Schema Containment:** Every `CREATE SCHEMA`, `CREATE SEQUENCE`, `CREATE TABLE`, `CREATE INDEX`, `CREATE UNIQUE INDEX`, `CREATE OR REPLACE FUNCTION`, `DROP TRIGGER`, and `CREATE TRIGGER` statement operates exclusively on `agent_system.*`.
2. **Audit Immutability Trigger:** `agent_system.prevent_audit_mutation()` + `trg_audit_logs_append_only` (`BEFORE UPDATE OR DELETE ON agent_system.audit_logs FOR EACH ROW`) prevents `UPDATE` and `DELETE` by ordinary application roles.
3. **Safety Constraints:**
   - `action_proposals.is_mock`: `CHECK (is_mock = TRUE)`
   - `action_executions.execution_mode`: `CHECK (execution_mode = 'mock_adapter')`
   - `action_executions.is_mock`: `CHECK (is_mock = TRUE)`
   - `fencing_token >= 0`, `attempts >= 0`, `version >= 1`, and status `CHECK` constraints on `task_execution_states` and `task_outbox`.
4. **Missing Role/Grant/RLS Statements (Milestone 2 Scope):** `0001_milestone1_agent_system_core.sql` does not yet include `REVOKE ALL ON SCHEMA agent_system FROM PUBLIC, anon, authenticated;`, `nexus_api_role`/`nexus_worker_role` grants, `SECURITY DEFINER` `read_user_profile_status`, or RLS policies. This is expected for Milestone 1, but runtime PostgreSQL persistence must not be enabled until Milestone 2 completes these controls.
5. **Trigger Function `search_path`:** `agent_system.prevent_audit_mutation()` only runs `RAISE EXCEPTION` (no object lookups), so it is not exploitable via `search_path`, though adding `SET search_path = ''` is recommended hardening.

---

## 3. Schema Isolation Findings

- **FinSight `public` Schema Untouched:** Zero `ALTER`, `DROP`, `INSERT`, `UPDATE`, `DELETE`, `GRANT`, `REVOKE`, or cross-schema `REFERENCES` touch `public.*`, `auth.*`, or `storage.*`.
- **PostgREST Exposure:** By default on Supabase, custom schemas are not exposed via the Data API unless explicitly added to `pgrst.db_schemas`. `agent_system` must remain excluded from PostgREST API exposure.

---

## 4. Data Model Compatibility

Cross-checked all 10 database objects against `src/data_access/db.py` and `src/data_access/postgres_repos.py`:

| Database Object | Python Consumer | Compatibility |
|---|---|---|
| `agent_system.fencing_token_seq` | `PostgresUnitOfWork.allocate_fencing_token` | Exact match (`BIGINT`, `CACHE 1`) |
| `agent_system.agent_tasks` | `PostgresTaskRepository` (`create_task`, `get_task`, `update_task`, `claim_next_task`, `complete_task_with_fencing`) | Exact match (partial unique index `uq_agent_tasks_owner_idempotency` matches `(owner_user_id, idempotency_key) WHERE idempotency_key IS NOT NULL`) |
| `agent_system.task_execution_states` | `PostgresTaskRepository` (`claim_next_task`, `complete_task_with_fencing`) | Exact match (`FOR UPDATE OF s SKIP LOCKED`, `idx_task_exec_states_claim`) |
| `agent_system.task_outbox` | `PostgresTaskRepository` (`create_task`, `get_outbox_record`, `reconcile_pending_outbox`, `mark_outbox_published`, `record_outbox_failure`) | Exact match (`UNIQUE(task_id)`, `idx_task_outbox_pending`) |
| `agent_system.action_proposals` | `PostgresApprovalRepository` | Exact match (`UNIQUE(idempotency_key)`, `is_mock = TRUE`) |
| `agent_system.approval_requests` | `PostgresApprovalRepository` | Exact match (`UNIQUE(action_id)`, `version`, `fencing_token`) |
| `agent_system.approval_decisions` | `PostgresApprovalRepository.update_approval` | Exact match (`ON DELETE RESTRICT`) |
| `agent_system.action_executions` | `PostgresExecutionRepository` | Exact match (`ON CONFLICT (action_id) DO UPDATE ... WHERE fencing_token < EXCLUDED.fencing_token`) |
| `agent_system.verification_records` | `PostgresVerificationRepository` | Exact match (`UNIQUE(execution_id)`) |
| `agent_system.audit_logs` | `PostgresAuditRepository.append_event` | Exact match (append-only trigger) |

All timestamps use `TIMESTAMPTZ` (timezone-aware UTC). Foreign keys on `approval_requests`, `approval_decisions`, `action_executions`, and `verification_records` use `ON DELETE RESTRICT` to prevent accidental cascade deletion of financial/audit history.

---

## 5. Supabase Compatibility

- **PostgreSQL 17.11:** All syntax (`CREATE SCHEMA IF NOT EXISTS`, `AS BIGINT`, `JSONB`, `TIMESTAMPTZ`, partial unique indexes, PL/pgSQL trigger) is natively supported.
- **Supavisor Transaction Pooler (`port 6543`):** `PostgresDatabase` (`src/data_access/db.py#L31-L42`) preserves `prepare_threshold=None`, disabling prepared statements for Supavisor transaction pooling compatibility.
- **Runtime User Warning:** The current `.env` authenticates as `postgres` (owner/superuser), which is suitable **only** for controlled migration execution and read-only verification—never for application runtime.

---

## 6. Required Roles and Grants (Before Runtime Use)

Before enabling `PERSISTENCE_BACKEND="postgres"` in staging or production (Milestone 2):
1. `REVOKE ALL ON SCHEMA agent_system FROM PUBLIC, anon, authenticated;`
2. Create narrowly scoped `nexus_api_role` and `nexus_worker_role` (no `SUPERUSER`, no `CREATEDB`, no DDL ownership, no `public` table access).
3. Grant `USAGE` on `agent_system` and `USAGE, SELECT` on `agent_system.fencing_token_seq` only to those roles.
4. Grant table-level DML following least privilege (`INSERT`-only on `audit_logs`, `action_proposals`, `approval_decisions`, `verification_records`; scoped `SELECT`/`INSERT`/`UPDATE` on task/approval/execution tables).
5. Implement `agent_system.read_user_profile_status(p_user_id UUID)` as `SECURITY DEFINER` with `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`, and `GRANT EXECUTE` solely to `nexus_api_role` and `nexus_worker_role`.
6. Enable RLS on all `agent_system.*` tables with transaction-local `set_config('request.jwt.claims', ..., true)`.

---

## 7. Migration Execution Risks & 8. Rollback / Recovery Considerations

- **Idempotency:** All objects use `IF NOT EXISTS`, `CREATE OR REPLACE FUNCTION`, and `DROP TRIGGER IF EXISTS ...; CREATE TRIGGER ...`, making repeat execution safe if no conflicting pre-existing `agent_system` objects exist.
- **Transaction Safety:** The current migration includes an explicit `BEGIN; ... COMMIT;` wrapper; its transaction boundaries were reviewed statically and it was not executed.
- **Rollback & Data Loss:** Forward-only schema creation. Once `agent_system` tables contain persisted tasks, approvals, executions, or audit logs, the reviewed rollback is **destructive** to those NEXUS records. It drops known owned objects and ends with `DROP SCHEMA ... RESTRICT`; unknown dependencies fail closed. Recovery requires a separate target-verified procedure and approved backup; this rollback script does not restore data.
- **Production Workload Impact:** Zero lock or I/O impact on existing FinSight `public` tables during creation.

---

## 9. Findings Summary by Severity

- **Critical:** None.
- **High:** None.
- **Medium:**
  - `MED-MIG-01`: Migration file lacks an explicit `BEGIN; ... COMMIT;` transaction wrapper.
  - `MED-MIG-02`: Least-privilege runtime roles (`nexus_api_role`, `nexus_worker_role`), explicit `REVOKE ALL ... FROM PUBLIC, anon, authenticated`, and RLS policies are deferred to Milestone 2 and are not yet present in `0001_milestone1_agent_system_core.sql`.
- **Low:**
  - `LOW-MIG-01`: `agent_system.prevent_audit_mutation()` omits `SET search_path = ''`.
  - `LOW-MIG-02`: `PostgresVerificationRepository.save` checks for existing rows via `SELECT` before `INSERT` rather than `ON CONFLICT (execution_id) DO NOTHING`, which could surface `UniqueViolation` under rare concurrent duplicate writes.

---

## 10. Final Recommendation

**Verdict: APPROVED WITH CONDITIONS**

1. Take a Supabase database backup/snapshot prior to execution.
2. Execute `migrations/0001_milestone1_agent_system_core.sql` inside a single `BEGIN; ... COMMIT;` transaction as the migration owner (`postgres`).
3. Verify `agent_system` is not exposed in PostgREST (`pgrst.db_schemas`) and revoke `PUBLIC`/`anon`/`authenticated` schema access.
4. Keep `PERSISTENCE_BACKEND="memory"` at runtime until Milestone 2 least-privilege roles, grants, and RLS policies are implemented and verified.
