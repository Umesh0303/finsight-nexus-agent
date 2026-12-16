-- Phase 10 Milestone 1 — Read-Only Post-Migration Verification Script
-- Execute after migrations/0001_milestone1_agent_system_core.sql.
-- Makes ZERO modifications to any schema or table.

-- 1. Verify all 9 expected agent_system tables exist
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'agent_system'
  AND table_type = 'BASE TABLE'
ORDER BY table_name;

-- 2. Verify fencing_token_seq exists
SELECT sequence_name, data_type
FROM information_schema.sequences
WHERE sequence_schema = 'agent_system'
  AND sequence_name = 'fencing_token_seq';

-- 3. Verify append-only audit trigger and hardened search_path on prevent_audit_mutation()
SELECT tgname, tgenabled
FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'agent_system'
  AND c.relname = 'audit_logs'
  AND tgname = 'trg_audit_logs_append_only';

SELECT p.proname, p.prosecdef, p.proconfig
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'agent_system'
  AND p.proname = 'prevent_audit_mutation';

-- 4. Verify PUBLIC, anon, and authenticated have no schema USAGE on agent_system
SELECT
    n.nspname AS schema_name,
    has_schema_privilege('public', n.oid, 'USAGE') AS public_usage,
    CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
         THEN has_schema_privilege('anon', n.oid, 'USAGE') ELSE NULL END AS anon_usage,
    CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated')
         THEN has_schema_privilege('authenticated', n.oid, 'USAGE') ELSE NULL END AS authenticated_usage
FROM pg_namespace n
WHERE n.nspname = 'agent_system';

-- 5. Confirm public schema table count remains intact
SELECT COUNT(*) AS public_table_count
FROM information_schema.tables
WHERE table_schema = 'public';
