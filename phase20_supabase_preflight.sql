-- Phase 20.5: Strictly Read-Only Supabase Preflight Verification
-- Run in Supabase SQL Editor BEFORE executing migrations 0001, 0002, 0006, 0007, 0008.
-- Modifies nothing; inspects current database state and prerequisites.

-- 1. PostgreSQL version and executing SQL Editor role
SELECT version() AS postgres_version, current_user AS executing_role;

-- 2. Verify existing FinSight public.profiles and public.fraud_alerts (must remain intact)
SELECT table_name, column_name, data_type, udt_name, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND (
    (table_name = 'profiles' AND column_name IN ('id', 'role', 'account_status', 'customer_id'))
    OR (table_name = 'fraud_alerts' AND column_name IN ('alert_id', 'customer_id'))
  )
ORDER BY table_name, ordinal_position;

-- 3. Check whether agent_system schema already exists
SELECT schema_name, schema_owner
FROM information_schema.schemata
WHERE schema_name = 'agent_system';

-- 4. Check existing tables inside agent_system (expected 0 rows on fresh initialization)
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'agent_system'
ORDER BY table_name;

-- 5. Check whether NEXUS runtime roles already exist
SELECT rolname, rolcanlogin, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolinherit
FROM pg_roles
WHERE rolname IN ('nexus_api_role', 'nexus_worker_role', 'nexus_api_login', 'nexus_worker_login')
ORDER BY rolname;

-- 6. Check Supabase client roles (expected: anon, authenticated)
SELECT rolname
FROM pg_roles
WHERE rolname IN ('anon', 'authenticated', 'service_role')
ORDER BY rolname;
