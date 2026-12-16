-- Phase 10 Milestone 1 — Schema-Scoped Rollback Procedure
-- WARNING:
--   1. This script drops ONLY `agent_system` and NEVER touches FinSight's `public` schema.
--   2. Dropping `agent_system` DESTROYS all persisted NEXUS tasks, approvals, executions,
--      verification records, and audit logs.
--   3. Do NOT run this on a populated database without a separately verified
--      recovery plan and explicit authorization.
--   4. This script does not restore data. Restore only through a separately
--      reviewed procedure after verifying an isolated target; never pass a
--      production/shared DSN or use destructive restore options by default.
--   5. No dependent objects outside the listed NEXUS objects are removed; the transaction
--      aborts if an external dependency prevents any DROP statement.

BEGIN;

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
DROP SCHEMA IF EXISTS agent_system RESTRICT;

COMMIT;
