# Phase 13 — Database Security Design (`agent_system` & `public` Isolation)

## 1. Schema Isolation
- All NEXUS persistence resides strictly in `agent_system` (`migrations/0001_milestone1_agent_system_core.sql`, `migrations/0002_milestone2_runtime_roles_and_rls.sql`).
- FinSight `public` schema is unmodified; `agent_system` is never exposed through PostgREST.

## 2. Runtime Role Separation
- **Migration Role:** Owner-controlled DDL execution only.
- **Runtime Roles:** `nexus_api_role` and `nexus_worker_role` (`NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`), with narrow `SELECT/INSERT/UPDATE` grants (no `TRUNCATE`, `DROP`, `ALTER`, or `UPDATE/DELETE` on `audit_logs`).
- **Prohibited:** `postgres` and `supabase_admin` are blocked at runtime by `PostgresDatabase.verify_non_privileged_runtime_role()`.

## 3. Transaction-Local Identity & RLS
- Every `PostgresDatabase.unit_of_work(actor_user_id=..., actor_role=..., actor_scope=..., is_worker=...)` call propagates identity via `set_config(..., %s, true)` (`is_local=true`), resetting automatically at transaction end for Supavisor transaction-pooler safety.
- All 9 `agent_system` tables have `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`.
- `agent_system.read_user_profile_status(UUID)` uses `SECURITY DEFINER`, `SET search_path = ''`, and `REVOKE ALL ... FROM PUBLIC`.
