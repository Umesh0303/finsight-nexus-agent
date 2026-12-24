-- Phase 20.5: Strictly Read-Only Supabase Post-Migration Verification
-- Run in Supabase SQL Editor AFTER executing 0001 -> 0002 -> 0006 -> 0007 -> 0008.
-- Modifies nothing; verifies tables, columns, roles, grants, RLS, policies, functions, and indexes.

-- 1. Verify agent_system schema exists
SELECT schema_name, schema_owner
FROM information_schema.schemata
WHERE schema_name = 'agent_system';

-- 2. Verify all 14 agent_system tables exist and have RLS enabled + FORCED
SELECT c.relname AS table_name,
       c.relrowsecurity AS rls_enabled,
       c.relforcerowsecurity AS rls_forced
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'agent_system'
  AND c.relkind = 'r'
ORDER BY c.relname;

-- 3. Verify agent_tasks.customer_id is TEXT (migration 0006)
SELECT table_name, column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'agent_system'
  AND table_name = 'agent_tasks'
  AND column_name = 'customer_id';

-- 4. Verify NEXUS runtime roles, attributes (all must be non-super, NOBYPASSRLS), and memberships
SELECT r.rolname,
       r.rolcanlogin,
       r.rolsuper,
       r.rolbypassrls,
       r.rolinherit,
       ARRAY_AGG(m_role.rolname ORDER BY m_role.rolname) FILTER (WHERE m_role.rolname IS NOT NULL) AS member_of
FROM pg_roles r
LEFT JOIN pg_auth_members am ON am.member = r.oid
LEFT JOIN pg_roles m_role ON m_role.oid = am.roleid
WHERE r.rolname IN ('nexus_api_role', 'nexus_worker_role', 'nexus_api_login', 'nexus_worker_login')
GROUP BY r.rolname, r.rolcanlogin, r.rolsuper, r.rolbypassrls, r.rolinherit
ORDER BY r.rolname;

-- 5. Verify PUBLIC, anon, and authenticated have ZERO privileges on agent_system tables
SELECT grantee, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE table_schema = 'agent_system'
  AND grantee IN ('PUBLIC', 'anon', 'authenticated')
ORDER BY grantee, table_name, privilege_type;

-- 6. Verify narrow privileges granted to nexus_api_role and nexus_worker_role
SELECT grantee, table_name, STRING_AGG(privilege_type, ', ' ORDER BY privilege_type) AS privileges
FROM information_schema.role_table_grants
WHERE table_schema = 'agent_system'
  AND grantee IN ('nexus_api_role', 'nexus_worker_role')
GROUP BY grantee, table_name
ORDER BY table_name, grantee;

-- 7. Verify all RLS policies on agent_system (including 0008 risk_analyst policy)
SELECT tablename, policyname, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'agent_system'
ORDER BY tablename, policyname;

-- 8. Verify Milestone 1 & 2 helper functions exist
SELECT p.proname AS function_name,
       p.prosecdef AS security_definer,
       p.proconfig AS search_path_config
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'agent_system'
ORDER BY p.proname;

-- 9. Verify Phase 19 indexes exist
SELECT tablename, indexname
FROM pg_indexes
WHERE schemaname = 'agent_system'
  AND indexname LIKE 'idx_%'
ORDER BY tablename, indexname;
