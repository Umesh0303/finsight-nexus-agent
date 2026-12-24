# Database Migration Review (`0001`, `0002`, `0003`)

| Migration | Scope | Security Controls | Status |
|---|---|---|---|
| `0001_milestone1_agent_system_core.sql` | `agent_system` schema, 9 tables, `fencing_token_seq`, `audit_logs` append-only trigger | Parameterized, `CHECK (is_mock = TRUE)`, `REVOKE ALL ... FROM PUBLIC/anon/authenticated` | Ready for M1 owner gate |
| `0002_milestone2_runtime_roles_and_rls.sql` | `nexus_api_role`, `nexus_worker_role`, `FORCE ROW LEVEL SECURITY` on all 9 tables, `read_user_profile_status(UUID)` | `NOBYPASSRLS` / `NOSUPERUSER`, `SET search_path = ''`, `REVOKE ALL ... FROM PUBLIC` | Ready for M2 owner gate |
| `0003_milestone3_readonly_data_gateway.sql` | 5 `SECURITY INVOKER` `gw_get_*` functions | `SECURITY INVOKER`, `SET search_path = ''`, `REVOKE ALL ... FROM PUBLIC`, `GRANT EXECUTE ... TO nexus_api_role, nexus_worker_role` | **NO-GO** until `public` schema export & `SELECT` grants verified |
