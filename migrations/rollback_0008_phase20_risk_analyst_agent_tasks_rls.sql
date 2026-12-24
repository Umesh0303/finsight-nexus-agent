-- Rollback for Phase 20.4: Restore Milestone 2 agent_tasks RLS policies

BEGIN;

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

COMMIT;
