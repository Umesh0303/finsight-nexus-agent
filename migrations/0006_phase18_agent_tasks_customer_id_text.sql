-- Phase 18: Widen agent_system.agent_tasks.customer_id from UUID to TEXT
-- STATUS: DRAFT FOR OWNER REVIEW ONLY. Do NOT execute against remote Supabase without approval.
-- Depends on: Migration 0001_milestone1_agent_system_core.sql
-- Preserves all existing UUID values as canonical lowercase UUID text strings
-- while allowing canonical FinSight customer IDs such as CUST00018630.

BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'agent_system'
          AND table_name = 'agent_tasks'
          AND column_name = 'customer_id'
          AND data_type = 'uuid'
    ) THEN
        ALTER TABLE agent_system.agent_tasks
            ALTER COLUMN customer_id TYPE TEXT
            USING customer_id::text;
    END IF;
END
$$;

COMMIT;
