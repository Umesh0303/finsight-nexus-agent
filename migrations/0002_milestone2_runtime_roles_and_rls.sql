-- Phase 13 / Milestone 2: Least-Privilege Runtime Roles, Transaction-Local Identity & RLS
-- NOTE: FOR OWNER REVIEW ONLY. Do NOT execute without explicit owner approval and M1 completion.
-- Preserves FinSight `public` schema untouched and never exposes `agent_system` via PostgREST.

BEGIN;

-- 1. Least-privilege non-postgres runtime roles + separate API/worker login identities
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_api_role') THEN
        CREATE ROLE nexus_api_role NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_worker_role') THEN
        CREATE ROLE nexus_worker_role NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_api_login') THEN
        CREATE ROLE nexus_api_login LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_worker_login') THEN
        CREATE ROLE nexus_worker_login LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT;
    END IF;
END
$$;

GRANT nexus_api_role TO nexus_api_login;
GRANT nexus_worker_role TO nexus_worker_login;

-- 2. Revoke all privileges from PUBLIC and Supabase client roles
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

-- 3. Narrow schema, table, and sequence grants for runtime roles
GRANT USAGE ON SCHEMA agent_system TO nexus_api_role, nexus_worker_role;

GRANT SELECT, INSERT, UPDATE ON agent_system.agent_tasks TO nexus_api_role, nexus_worker_role;
GRANT SELECT, INSERT, UPDATE ON agent_system.task_execution_states TO nexus_api_role, nexus_worker_role;
GRANT SELECT, INSERT, UPDATE ON agent_system.task_outbox TO nexus_api_role, nexus_worker_role;
GRANT SELECT, INSERT ON agent_system.action_proposals TO nexus_api_role, nexus_worker_role;
GRANT SELECT, INSERT, UPDATE ON agent_system.approval_requests TO nexus_api_role, nexus_worker_role;
GRANT SELECT, INSERT ON agent_system.approval_decisions TO nexus_api_role, nexus_worker_role;
GRANT SELECT, INSERT ON agent_system.action_executions TO nexus_api_role, nexus_worker_role;
GRANT SELECT, INSERT ON agent_system.verification_records TO nexus_api_role, nexus_worker_role;
GRANT SELECT, INSERT ON agent_system.audit_logs TO nexus_api_role, nexus_worker_role;

GRANT USAGE, SELECT ON SEQUENCE agent_system.fencing_token_seq TO nexus_api_role, nexus_worker_role;

-- 4. Transaction-local identity helpers (Supavisor transaction-pooler safe)
CREATE OR REPLACE FUNCTION agent_system.current_actor_user_id()
RETURNS UUID
LANGUAGE sql
STABLE
SET search_path = ''
AS $$
    SELECT NULLIF(pg_catalog.current_setting('nexus.actor_user_id', true), '')::uuid;
$$;

CREATE OR REPLACE FUNCTION agent_system.current_actor_role()
RETURNS TEXT
LANGUAGE sql
STABLE
SET search_path = ''
AS $$
    SELECT NULLIF(pg_catalog.current_setting('nexus.actor_role', true), '');
$$;

CREATE OR REPLACE FUNCTION agent_system.current_actor_scope()
RETURNS TEXT
LANGUAGE sql
STABLE
SET search_path = ''
AS $$
    SELECT NULLIF(pg_catalog.current_setting('nexus.actor_scope', true), '');
$$;

CREATE OR REPLACE FUNCTION agent_system.current_actor_is_worker()
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SET search_path = ''
AS $$
    SELECT COALESCE(NULLIF(pg_catalog.current_setting('nexus.is_worker', true), ''), 'false')::boolean;
$$;

-- 5. Secure SECURITY DEFINER profile-status lookup (reads public.profiles without modifying public)
CREATE OR REPLACE FUNCTION agent_system.read_user_profile_status(target_user_id UUID)
RETURNS TABLE (user_id UUID, role TEXT, account_status TEXT)
LANGUAGE sql
SECURITY DEFINER
STABLE
SET search_path = ''
AS $$
    SELECT p.id AS user_id, p.role::text AS role, p.account_status::text AS account_status
    FROM public.profiles AS p
    WHERE p.id = target_user_id
    LIMIT 1;
$$;

REVOKE ALL ON FUNCTION agent_system.read_user_profile_status(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_system.read_user_profile_status(UUID) TO nexus_api_role, nexus_worker_role;
GRANT EXECUTE ON FUNCTION agent_system.current_actor_user_id() TO nexus_api_role, nexus_worker_role;
GRANT EXECUTE ON FUNCTION agent_system.current_actor_role() TO nexus_api_role, nexus_worker_role;
GRANT EXECUTE ON FUNCTION agent_system.current_actor_scope() TO nexus_api_role, nexus_worker_role;
GRANT EXECUTE ON FUNCTION agent_system.current_actor_is_worker() TO nexus_api_role, nexus_worker_role;

-- 6. Enable and FORCE Row-Level Security on all agent_system tables
ALTER TABLE agent_system.agent_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.agent_tasks FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.task_execution_states ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.task_execution_states FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.task_outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.task_outbox FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.action_proposals ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.action_proposals FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.approval_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.approval_requests FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.approval_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.approval_decisions FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.action_executions ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.action_executions FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.verification_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.verification_records FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.audit_logs FORCE ROW LEVEL SECURITY;

-- 7. Fail-closed RLS policies
DROP POLICY IF EXISTS p_agent_tasks_select ON agent_system.agent_tasks;
CREATE POLICY p_agent_tasks_select ON agent_system.agent_tasks
    FOR SELECT
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR (
            agent_system.current_actor_role() = 'business_analyst'
            AND owner_user_id = agent_system.current_actor_user_id()
            AND owner_role = agent_system.current_actor_role()
        )
    );

DROP POLICY IF EXISTS p_agent_tasks_insert ON agent_system.agent_tasks;
CREATE POLICY p_agent_tasks_insert ON agent_system.agent_tasks
    FOR INSERT
    WITH CHECK (
        agent_system.current_actor_role() IN ('admin', 'business_analyst')
        AND owner_user_id = agent_system.current_actor_user_id()
        AND owner_role = agent_system.current_actor_role()
    );

DROP POLICY IF EXISTS p_agent_tasks_update ON agent_system.agent_tasks;
CREATE POLICY p_agent_tasks_update ON agent_system.agent_tasks
    FOR UPDATE
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR (
            agent_system.current_actor_role() = 'business_analyst'
            AND owner_user_id = agent_system.current_actor_user_id()
            AND owner_role = agent_system.current_actor_role()
        )
    );

DROP POLICY IF EXISTS p_task_exec_states_all ON agent_system.task_execution_states;
CREATE POLICY p_task_exec_states_all ON agent_system.task_execution_states
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR EXISTS (
            SELECT 1 FROM agent_system.agent_tasks t
            WHERE t.task_id = task_execution_states.task_id
              AND t.owner_user_id = agent_system.current_actor_user_id()
              AND t.owner_role = agent_system.current_actor_role()
        )
    );

DROP POLICY IF EXISTS p_task_outbox_all ON agent_system.task_outbox;
CREATE POLICY p_task_outbox_all ON agent_system.task_outbox
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR EXISTS (
            SELECT 1 FROM agent_system.agent_tasks t
            WHERE t.task_id = task_outbox.task_id
              AND t.owner_user_id = agent_system.current_actor_user_id()
              AND t.owner_role = agent_system.current_actor_role()
        )
    );

DROP POLICY IF EXISTS p_action_proposals_all ON agent_system.action_proposals;
CREATE POLICY p_action_proposals_all ON agent_system.action_proposals
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR (
            agent_system.current_actor_role() = 'business_analyst'
            AND permitted_scope = agent_system.current_actor_scope()
        )
    );

DROP POLICY IF EXISTS p_approval_requests_all ON agent_system.approval_requests;
CREATE POLICY p_approval_requests_all ON agent_system.approval_requests
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR (
            agent_system.current_actor_role() = 'business_analyst'
            AND scope = agent_system.current_actor_scope()
        )
    );

DROP POLICY IF EXISTS p_approval_decisions_all ON agent_system.approval_decisions;
CREATE POLICY p_approval_decisions_all ON agent_system.approval_decisions
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR EXISTS (
            SELECT 1 FROM agent_system.approval_requests r
            WHERE r.approval_id = approval_decisions.approval_id
              AND r.scope = agent_system.current_actor_scope()
        )
    );

DROP POLICY IF EXISTS p_action_executions_all ON agent_system.action_executions;
CREATE POLICY p_action_executions_all ON agent_system.action_executions
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR EXISTS (
            SELECT 1 FROM agent_system.approval_requests r
            WHERE r.action_id = action_executions.action_id
              AND r.scope = agent_system.current_actor_scope()
        )
    );

DROP POLICY IF EXISTS p_verification_records_all ON agent_system.verification_records;
CREATE POLICY p_verification_records_all ON agent_system.verification_records
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR EXISTS (
            SELECT 1 FROM agent_system.approval_requests r
            WHERE r.action_id = verification_records.action_id
              AND r.scope = agent_system.current_actor_scope()
        )
    );

DROP POLICY IF EXISTS p_audit_logs_insert ON agent_system.audit_logs;
CREATE POLICY p_audit_logs_insert ON agent_system.audit_logs
    FOR INSERT
    WITH CHECK (true);

DROP POLICY IF EXISTS p_audit_logs_select ON agent_system.audit_logs;
CREATE POLICY p_audit_logs_select ON agent_system.audit_logs
    FOR SELECT
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
    );

COMMIT;
