# Phase 13 — Owner Approvals & Blockers

## 1. SQL Scripts Prepared (NOT Executed)
- `migrations/0001_milestone1_agent_system_core.sql` (M1 core schema — existing, unapplied)
- `migrations/0002_milestone2_runtime_roles_and_rls.sql` (M2 runtime roles, RLS, and `read_user_profile_status` — new, unapplied)

## 2. Mandatory Owner Approvals Required Before Live Execution
1. **Backup / Risk Gate:** Backup execution was previously waived by the owner; no backup or restore is claimed. Owner must explicitly authorize M1 migration risk posture before applying DDL.
2. **M1 Migration Execution:** Owner authorization required to run `0001_milestone1_agent_system_core.sql`.
3. **M2 Role, RLS & RPC Deployment:** Owner authorization required to run `0002_milestone2_runtime_roles_and_rls.sql` and provision login credentials bound to `nexus_api_role` and `nexus_worker_role`.
4. **Isolated Test Database (`NEXUS_TEST_DATABASE_URL`):** Owner must provision an isolated disposable test DB (`agent_system_test*`) to run the 3 skipped live PostgreSQL tests.
5. **Live Supabase Auth / RLS Check:** Owner must execute live Swagger JWT verification (`GET /api/v1/audit/logs`).
