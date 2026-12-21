-- Phase 15 — Complete Schema-Scoped Rollback Procedure (Migrations 0001, 0002, and 0003)
-- WARNING:
--   1. Drops ONLY `agent_system` objects and NEXUS runtime roles; NEVER touches FinSight's `public` schema.
--   2. Dropping `agent_system` DESTROYS all persisted NEXUS tasks, approvals, executions,
--      verification records, and audit logs.
--   3. Do NOT use CASCADE; every dependent object is dropped explicitly in dependency order.
--   4. Do NOT run without explicit owner authorization and a verified recovery plan.

BEGIN;

-- 1. Drop Migration 0003/0005 read-only data gateway functions
DROP FUNCTION IF EXISTS agent_system.gw_get_customer_segments(TEXT, DATE, DATE, INTEGER);
DROP FUNCTION IF EXISTS agent_system.gw_get_merchant_analytics(TEXT, TEXT, DATE, DATE, INTEGER);
DROP FUNCTION IF EXISTS agent_system.gw_get_fraud_alerts(TEXT);
DROP FUNCTION IF EXISTS agent_system.gw_get_transaction_history(TEXT);
DROP FUNCTION IF EXISTS agent_system.gw_get_account_balances(TEXT);

-- 2. Drop Migration 0001/0002/0005 tables (and their attached RLS policies), trigger function, and sequence in dependency order
DROP TABLE IF EXISTS agent_system.atlas_query_audit;
DROP TABLE IF EXISTS agent_system.atlas_query_budgets;
DROP TABLE IF EXISTS agent_system.verification_records;
DROP TABLE IF EXISTS agent_system.action_executions;
DROP TABLE IF EXISTS agent_system.approval_decisions;
DROP TABLE IF EXISTS agent_system.approval_requests;
DROP TABLE IF EXISTS agent_system.task_outbox;
DROP TABLE IF EXISTS agent_system.task_execution_states;
DROP TABLE IF EXISTS agent_system.action_proposals;
DROP TABLE IF EXISTS agent_system.agent_tasks;
DROP TABLE IF EXISTS agent_system.audit_logs;
DROP FUNCTION IF EXISTS agent_system.prevent_audit_mutation();
DROP SEQUENCE IF EXISTS agent_system.fencing_token_seq;

-- 3. Drop Migration 0002 profile-status function and transaction-local identity helpers
DROP FUNCTION IF EXISTS agent_system.read_user_profile_status(UUID);
DROP FUNCTION IF EXISTS agent_system.current_actor_is_worker();
DROP FUNCTION IF EXISTS agent_system.current_actor_scope();
DROP FUNCTION IF EXISTS agent_system.current_actor_role();
DROP FUNCTION IF EXISTS agent_system.current_actor_user_id();

-- 4. Drop agent_system schema strictly (fails safely if any unknown dependent object remains)
--    See scripts/db/rollback_nexus_roles.sql to drop nexus_api_role / nexus_worker_role.
DROP SCHEMA IF EXISTS agent_system RESTRICT;

COMMIT;
