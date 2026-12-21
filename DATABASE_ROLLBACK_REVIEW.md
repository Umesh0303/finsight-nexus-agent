# Database Rollback Review

- **Schema Rollback (`scripts/db/rollback_agent_system.sql`):**
  - Drops all `0003` gateway functions (`gw_get_customer_segmentation()`, `gw_get_merchant_analytics()`, `gw_get_fraud_alerts(UUID)`, `gw_get_transaction_history(UUID)`, `gw_get_account_balances(UUID)`).
  - Drops all `0002` functions (`read_user_profile_status(UUID)`, `current_actor_is_worker()`, `current_actor_scope()`, `current_actor_role()`, `current_actor_user_id()`).
  - Drops all `0001` tables (`verification_records`, `action_executions`, `approval_decisions`, `approval_requests`, `task_outbox`, `task_execution_states`, `action_proposals`, `agent_tasks`, `audit_logs`), `prevent_audit_mutation()`, and `fencing_token_seq`.
  - Executes `DROP SCHEMA IF EXISTS agent_system RESTRICT;` (zero `CASCADE`).
- **Role Rollback (`scripts/db/rollback_nexus_roles.sql`):**
  - Drops `nexus_worker_role` and `nexus_api_role` cleanly after `rollback_agent_system.sql` without `CASCADE`.
- **Verification:** `tests/phase15/test_remediation_and_rollback.py` and `tests/phase10/test_migration_remediation.py` both pass.
