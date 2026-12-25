-- Phase 29: Read-Only Verification Queries for ATLAS Live Aggregate Gateway (0009)
-- Run in Staging Supabase SQL Editor AFTER executing 0009_phase29_atlas_live_aggregate_gateway.sql.
-- Note: Behavioral assertions (unauthorized roles, bad dates, <5 cohorts, 30/hr budget)
-- require application-level or staging SQL test execution (see PHASE29_2_STAGING_SECURITY_TEST_PLAN.md).

-- 1. Verify both gateway functions exist, are SECURITY DEFINER, VOLATILE, and lock search_path = ''
SELECT p.proname AS function_name,
       pg_get_userbyid(p.proowner) AS function_owner,
       p.prosecdef AS security_definer,
       p.provolatile AS volatility,
       p.proconfig AS function_config
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'agent_system'
  AND p.proname IN ('gw_get_merchant_analytics', 'gw_get_customer_segments')
ORDER BY p.proname;

-- 2. Verify EXECUTE grants: ONLY nexus_api_role & nexus_worker_role (zero PUBLIC/anon/authenticated)
SELECT routine_name, grantee, privilege_type
FROM information_schema.routine_privileges
WHERE routine_schema = 'agent_system'
  AND routine_name IN ('gw_get_merchant_analytics', 'gw_get_customer_segments')
ORDER BY routine_name, grantee;

-- 3. Verify ENABLE + FORCE ROW LEVEL SECURITY on atlas_query_budgets & atlas_query_audit
SELECT c.relname AS table_name,
       c.relrowsecurity AS rls_enabled,
       c.relforcerowsecurity AS rls_forced
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'agent_system'
  AND c.relname IN ('atlas_query_budgets', 'atlas_query_audit')
ORDER BY c.relname;

-- 4. Verify budget & audit table grants (zero PUBLIC/anon/authenticated; zero direct DML for runtime roles)
SELECT grantee, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE table_schema = 'agent_system'
  AND table_name IN ('atlas_query_budgets', 'atlas_query_audit')
ORDER BY table_name, grantee, privilege_type;

-- 5. Verify RLS policies on atlas_query_budgets & atlas_query_audit
SELECT tablename, policyname, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'agent_system'
  AND tablename IN ('atlas_query_budgets', 'atlas_query_audit')
ORDER BY tablename, policyname;
