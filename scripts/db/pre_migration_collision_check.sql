-- Phase 10 Milestone 1 — Read-Only Pre-Migration Collision & Environment Check
-- Execute before migrations/0001_milestone1_agent_system_core.sql.
-- Makes ZERO modifications to any schema or table.

SELECT
    current_database() AS database_name,
    current_user AS connected_user,
    current_schema() AS default_schema,
    version() AS postgres_version;

SELECT EXISTS (
    SELECT 1
    FROM information_schema.schemata
    WHERE schema_name = 'agent_system'
) AS agent_system_schema_exists;

-- Collision check: any pre-existing tables, sequences, or routines in agent_system
SELECT table_name, table_type
FROM information_schema.tables
WHERE table_schema = 'agent_system'
ORDER BY table_name;

SELECT sequence_name
FROM information_schema.sequences
WHERE sequence_schema = 'agent_system'
ORDER BY sequence_name;

SELECT routine_name, routine_type
FROM information_schema.routines
WHERE routine_schema = 'agent_system'
ORDER BY routine_name;

-- Confirm Supabase client roles exist for conditional REVOKE statements
SELECT rolname
FROM pg_roles
WHERE rolname IN ('anon', 'authenticated')
ORDER BY rolname;

-- Baseline count of existing public schema tables (must remain unchanged post-migration)
SELECT COUNT(*) AS public_table_count
FROM information_schema.tables
WHERE table_schema = 'public';
