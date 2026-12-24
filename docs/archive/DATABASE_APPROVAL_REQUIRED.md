# Database Approval Required (Phase 2 Gate)

The following SQL scripts are prepared and **NOT executed**:
1. `migrations/0001_milestone1_agent_system_core.sql` — Creates `agent_system` schema, `fencing_token_seq`, 9 core tables, append-only `audit_logs` trigger, and revokes `PUBLIC`/`anon`/`authenticated`.
2. `migrations/0002_milestone2_runtime_roles_and_rls.sql` — Creates `nexus_api_role` and `nexus_worker_role` (`NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`), enables & forces RLS on all 9 `agent_system` tables, and adds `agent_system.read_user_profile_status(UUID)` (`SECURITY DEFINER`, `SET search_path = ''`).

**Required Owner Actions:**
- Authorize M1 backup/risk posture and execution of `0001_milestone1_agent_system_core.sql`.
- Authorize `0002_milestone2_runtime_roles_and_rls.sql` and provision runtime login credentials bound to `nexus_api_role` and `nexus_worker_role`.
- Provision an isolated `NEXUS_TEST_DATABASE_URL` (`agent_system_test*`) to run the 3 skipped live PostgreSQL tests.
