-- Phase 10 Milestone 1: Core agent_system PostgreSQL persistence schema
-- NOTE: Do NOT apply to production Supabase without explicit approval and backup.
-- Intended for isolated integration tests and Milestone 2 staging review.

BEGIN;

CREATE SCHEMA IF NOT EXISTS agent_system;

CREATE SEQUENCE IF NOT EXISTS agent_system.fencing_token_seq
    AS BIGINT
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE TABLE IF NOT EXISTS agent_system.agent_tasks (
    task_id UUID PRIMARY KEY,
    owner_user_id UUID NOT NULL,
    owner_role TEXT NOT NULL,
    query TEXT NOT NULL,
    customer_id UUID NULL,
    idempotency_key TEXT NULL,
    payload_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    selected_agents JSONB NOT NULL DEFAULT '[]'::jsonb,
    plan_json JSONB NULL,
    result_json JSONB NULL,
    error TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_tasks_owner_idempotency
    ON agent_system.agent_tasks (owner_user_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_agent_tasks_owner_created
    ON agent_system.agent_tasks (owner_user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_agent_tasks_status_updated
    ON agent_system.agent_tasks (status, updated_at);

CREATE TABLE IF NOT EXISTS agent_system.task_execution_states (
    task_id UUID PRIMARY KEY REFERENCES agent_system.agent_tasks (task_id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'lease_expired', 'completed', 'failed', 'cancelled')),
    worker_id TEXT NULL,
    fencing_token BIGINT NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    lease_expires_at TIMESTAMPTZ NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_task_exec_states_claim
    ON agent_system.task_execution_states (status, lease_expires_at);

CREATE TABLE IF NOT EXISTS agent_system.task_outbox (
    outbox_id UUID PRIMARY KEY,
    task_id UUID NOT NULL UNIQUE REFERENCES agent_system.agent_tasks (task_id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('pending', 'published', 'acknowledged', 'dead_letter')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_retry_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    published_at TIMESTAMPTZ NULL,
    acknowledged_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_task_outbox_pending
    ON agent_system.task_outbox (status, next_retry_at);

CREATE TABLE IF NOT EXISTS agent_system.action_proposals (
    action_id UUID PRIMARY KEY,
    task_id UUID NOT NULL,
    source_agent TEXT NOT NULL,
    action_type TEXT NOT NULL,
    risk_tier TEXT NOT NULL,
    target_resource_type TEXT NOT NULL,
    target_resource_id TEXT NOT NULL,
    proposed_parameters JSONB NOT NULL,
    permitted_scope TEXT NOT NULL,
    requester_user_id UUID NOT NULL,
    requester_role TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_hash TEXT NOT NULL,
    proposal_json JSONB NOT NULL,
    is_mock BOOLEAN NOT NULL CHECK (is_mock = TRUE),
    created_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_action_proposals_task_id
    ON agent_system.action_proposals (task_id);

CREATE TABLE IF NOT EXISTS agent_system.approval_requests (
    approval_id UUID PRIMARY KEY,
    action_id UUID NOT NULL UNIQUE REFERENCES agent_system.action_proposals (action_id) ON DELETE RESTRICT,
    task_id UUID NOT NULL,
    requester_user_id UUID NOT NULL,
    approver_user_id UUID NULL,
    status TEXT NOT NULL,
    scope TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    fencing_token BIGINT NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    request_json JSONB NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    decided_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_approval_requests_task_id
    ON agent_system.approval_requests (task_id);

CREATE INDEX IF NOT EXISTS idx_approval_requests_status_expires
    ON agent_system.approval_requests (status, expires_at);

CREATE TABLE IF NOT EXISTS agent_system.approval_decisions (
    decision_id UUID PRIMARY KEY,
    approval_id UUID NOT NULL REFERENCES agent_system.approval_requests (approval_id) ON DELETE RESTRICT,
    action_id UUID NOT NULL,
    actor_user_id UUID NOT NULL,
    decision TEXT NOT NULL,
    expected_payload_hash TEXT NOT NULL,
    rejection_reason TEXT NULL,
    correlation_id TEXT NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS agent_system.action_executions (
    execution_id UUID PRIMARY KEY,
    action_id UUID NOT NULL UNIQUE REFERENCES agent_system.approval_requests (action_id) ON DELETE RESTRICT,
    approval_id UUID NOT NULL,
    action_type TEXT NOT NULL,
    status TEXT NOT NULL,
    verification_status TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_hash TEXT NOT NULL,
    fencing_token BIGINT NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
    execution_mode TEXT NOT NULL CHECK (execution_mode = 'mock_adapter'),
    is_mock BOOLEAN NOT NULL CHECK (is_mock = TRUE),
    outcome_json JSONB NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ NULL,
    failure_reason TEXT NULL
);

CREATE TABLE IF NOT EXISTS agent_system.verification_records (
    verification_id UUID PRIMARY KEY,
    execution_id UUID NOT NULL UNIQUE REFERENCES agent_system.action_executions (execution_id) ON DELETE RESTRICT,
    action_id UUID NOT NULL,
    idempotency_key TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    verification_status TEXT NOT NULL,
    result_json JSONB NOT NULL,
    checked_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_verification_records_action_id
    ON agent_system.verification_records (action_id);

CREATE TABLE IF NOT EXISTS agent_system.audit_logs (
    event_id UUID PRIMARY KEY,
    request_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    access_decision TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    user_id UUID NULL,
    canonical_role TEXT NULL,
    requesting_agent TEXT NULL,
    requested_tool TEXT NULL,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at
    ON agent_system.audit_logs (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_logs_user_created
    ON agent_system.audit_logs (user_id, created_at DESC);

CREATE OR REPLACE FUNCTION agent_system.prevent_audit_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
    RAISE EXCEPTION 'agent_system.audit_logs is append-only; UPDATE and DELETE are prohibited';
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON agent_system.audit_logs;
CREATE TRIGGER trg_audit_logs_append_only
    BEFORE UPDATE OR DELETE ON agent_system.audit_logs
    FOR EACH ROW
    EXECUTE FUNCTION agent_system.prevent_audit_mutation();

-- Least-privilege default lockdown: revoke all access from PUBLIC and Supabase client roles.
-- Milestone 2 will grant narrow permissions to nexus_api_role and nexus_worker_role and enable RLS.
REVOKE ALL ON SCHEMA agent_system FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA agent_system FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA agent_system FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA agent_system FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON SCHEMA agent_system FROM anon';
        EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA agent_system FROM anon';
        EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA agent_system FROM anon';
        EXECUTE 'REVOKE ALL ON ALL FUNCTIONS IN SCHEMA agent_system FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'REVOKE ALL ON SCHEMA agent_system FROM authenticated';
        EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA agent_system FROM authenticated';
        EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA agent_system FROM authenticated';
        EXECUTE 'REVOKE ALL ON ALL FUNCTIONS IN SCHEMA agent_system FROM authenticated';
    END IF;
END
$$;

COMMIT;
