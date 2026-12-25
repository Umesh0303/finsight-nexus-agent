-- Phase 29.2: Strictly Read-Only Staging Preflight SQL
-- Run in Staging Supabase SQL Editor BEFORE executing migration 0009.
-- SELECT-only: modifies zero objects and outputs zero customer PII.

-- 1. Environment and database identity
SELECT current_database() AS database_name,
       current_user AS current_user,
       session_user AS session_user,
       current_schema() AS current_schema,
       version() AS postgres_version;

-- 2. Check agent_system schema and existing tables
SELECT schema_name, schema_owner
FROM information_schema.schemata
WHERE schema_name = 'agent_system';

SELECT c.relname AS table_name,
       c.relrowsecurity AS rls_enabled,
       c.relforcerowsecurity AS rls_forced
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'agent_system'
  AND c.relkind = 'r'
ORDER BY c.relname;

-- 3. Check required Milestone 2 helper functions (ownership, SECURITY DEFINER, search_path)
SELECT p.proname AS function_name,
       pg_get_userbyid(p.proowner) AS function_owner,
       p.prosecdef AS security_definer,
       p.proconfig AS function_config
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'agent_system'
  AND p.proname IN ('current_actor_user_id', 'current_actor_role', 'current_actor_is_worker')
ORDER BY p.proname;

-- 4. Check required runtime roles & memberships (must be non-super, NOBYPASSRLS)
SELECT r.rolname,
       r.rolcanlogin,
       r.rolsuper,
       r.rolbypassrls,
       r.rolinherit,
       ARRAY_AGG(m.rolname ORDER BY m.rolname) FILTER (WHERE m.rolname IS NOT NULL) AS member_of
FROM pg_roles r
LEFT JOIN pg_auth_members am ON am.member = r.oid
LEFT JOIN pg_roles m ON m.oid = am.roleid
WHERE r.rolname IN ('nexus_api_role', 'nexus_worker_role', 'nexus_api_login', 'nexus_worker_login')
GROUP BY r.rolname, r.rolcanlogin, r.rolsuper, r.rolbypassrls, r.rolinherit
ORDER BY r.rolname;

-- 5. Check whether Phase 29 objects already exist
SELECT p.proname AS existing_phase29_function
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'agent_system'
  AND p.proname IN ('gw_get_merchant_analytics', 'gw_get_customer_segments')
ORDER BY p.proname;

SELECT table_name AS existing_phase29_table
FROM information_schema.tables
WHERE table_schema = 'agent_system'
  AND table_name IN ('atlas_query_budgets', 'atlas_query_audit')
ORDER BY table_name;

-- 6. Check existing grants on agent_system tables for PUBLIC, anon, authenticated
SELECT grantee, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE table_schema = 'agent_system'
  AND grantee IN ('PUBLIC', 'anon', 'authenticated')
ORDER BY grantee, table_name, privilege_type;

-- 7. Verify public schema dependencies (columns only, zero customer rows)
SELECT table_name, column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND (
    (table_name = 'merchants' AND column_name IN ('merchant_id', 'merchant_name', 'category', 'merchant_city'))
    OR (table_name = 'customers' AND column_name IN ('customer_id', 'segment'))
    OR (table_name = 'transactions' AND column_name IN ('transaction_id', 'customer_id', 'merchant_id', 'txn_datetime', 'amount_inr'))
  )
ORDER BY table_name, ordinal_position;
