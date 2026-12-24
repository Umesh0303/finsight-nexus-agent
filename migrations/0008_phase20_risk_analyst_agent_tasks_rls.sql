-- Phase 20.4: Allow risk_analyst to own/read/update its own tasks in agent_system.agent_tasks
-- Depends on: 0001_milestone1_agent_system_core.sql, 0002_milestone2_runtime_roles_and_rls.sql
-- Non-destructive, idempotent RLS policy update preserving owner_user_id isolation.

BEGIN;

DROP POLICY IF EXISTS p_agent_tasks_select ON agent_system.agent_tasks;
CREATE POLICY p_agent_tasks_select ON agent_system.agent_tasks
    FOR SELECT
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR (
            agent_system.current_actor_role() IN ('business_analyst', 'risk_analyst')
            AND owner_user_id = agent_system.current_actor_user_id()
            AND owner_role = agent_system.current_actor_role()
        )
    );

DROP POLICY IF EXISTS p_agent_tasks_insert ON agent_system.agent_tasks;
CREATE POLICY p_agent_tasks_insert ON agent_system.agent_tasks
    FOR INSERT
    WITH CHECK (
        agent_system.current_actor_role() IN ('admin', 'business_analyst', 'risk_analyst')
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
            agent_system.current_actor_role() IN ('business_analyst', 'risk_analyst')
            AND owner_user_id = agent_system.current_actor_user_id()
            AND owner_role = agent_system.current_actor_role()
        )
    );

COMMIT;
