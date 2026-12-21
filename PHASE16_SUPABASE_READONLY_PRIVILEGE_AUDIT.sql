-- ============================================================================
-- NEXUS Phase 16.4 — Read-Only Supabase Privilege & RLS Audit
-- ============================================================================
-- Target Tables:
--   public.customers, public.accounts, public.transactions,
--   public.fraud_alerts, public.merchants
--
-- STRICTLY READ-ONLY: Contains SELECT-only catalog and information_schema queries.
-- Makes ZERO modifications to roles, grants, policies, tables, or data.
-- Highlight and run one Query block at a time in Supabase SQL Editor.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- Query 1: Table-Level Privileges (SELECT, INSERT, UPDATE, DELETE, TRUNCATE,
--          REFERENCES, TRIGGER)
-- Interpretation: Any INSERT/UPDATE/DELETE/TRUNCATE/REFERENCES grant for
-- `authenticated`, `anon`, or `PUBLIC` will cause Phase 16 Preflight 1 to abort
-- and indicates an existing FinSight app or default-grant dependency to review.
-- ----------------------------------------------------------------------------
SELECT
    tp.table_schema,
    tp.table_name,
    tp.grantee,
    tp.privilege_type,
    tp.is_grantable
FROM information_schema.table_privileges AS tp
WHERE tp.table_schema = 'public'
  AND tp.table_name IN (
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchants'
  )
ORDER BY tp.table_name, tp.grantee, tp.privilege_type;


-- ----------------------------------------------------------------------------
-- Query 2: Column-Level Privileges (SELECT, INSERT, UPDATE, REFERENCES)
-- Interpretation: In PostgreSQL, column-level grants can survive a table-level
-- REVOKE. Any row returned here for `authenticated`, `anon`, or `PUBLIC` must
-- be explicitly reviewed before applying Phase 16.
-- ----------------------------------------------------------------------------
SELECT
    cp.table_schema,
    cp.table_name,
    cp.column_name,
    cp.grantee,
    cp.privilege_type,
    cp.is_grantable
FROM information_schema.column_privileges AS cp
WHERE cp.table_schema = 'public'
  AND cp.table_name IN (
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchants'
  )
ORDER BY cp.table_name, cp.column_name, cp.grantee, cp.privilege_type;


-- ----------------------------------------------------------------------------
-- Query 3: Role Attributes & Inherited Role Memberships
-- Interpretation: Confirms which roles are superuser/BYPASSRLS (`service_role`)
-- and whether `anon` or `authenticated` inherit privileges from parent roles.
-- ----------------------------------------------------------------------------
WITH RECURSIVE role_tree AS (
    SELECT
        r.oid AS member_oid,
        r.rolname::text AS base_role,
        r.oid AS granted_oid,
        r.rolname::text AS inherited_role,
        0 AS depth
    FROM pg_catalog.pg_roles AS r
    WHERE r.rolname IN ('anon', 'authenticated', 'service_role', 'postgres')
    UNION ALL
    SELECT
        rt.member_oid,
        rt.base_role,
        parent.oid AS granted_oid,
        parent.rolname::text AS inherited_role,
        rt.depth + 1
    FROM role_tree AS rt
    JOIN pg_catalog.pg_auth_members AS am ON am.member = rt.granted_oid
    JOIN pg_catalog.pg_roles AS parent ON parent.oid = am.roleid
)
SELECT
    rt.base_role,
    rt.inherited_role,
    rt.depth,
    r.rolsuper AS is_superuser,
    r.rolbypassrls AS bypasses_rls,
    r.rolinherit AS inherits_privileges,
    r.rolcanlogin AS can_login
FROM role_tree AS rt
JOIN pg_catalog.pg_roles AS r ON r.oid = rt.granted_oid
ORDER BY rt.base_role, rt.depth, rt.inherited_role;


-- ----------------------------------------------------------------------------
-- Query 4: Table Owners, RLS Enabled Status, and FORCE RLS Status
-- Interpretation: Confirms table owner (`postgres` etc.) and whether
-- `relrowsecurity` is TRUE and `relforcerowsecurity` is FALSE as expected.
-- ----------------------------------------------------------------------------
SELECT
    n.nspname AS schema_name,
    c.relname AS table_name,
    pg_catalog.pg_get_userbyid(c.relowner) AS table_owner,
    c.relrowsecurity AS rls_enabled,
    c.relforcerowsecurity AS rls_forced
FROM pg_catalog.pg_class AS c
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN (
      'profiles',
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchants'
  )
ORDER BY c.relname;


-- ----------------------------------------------------------------------------
-- Query 5: All Existing RLS Policies on Target Tables & `public.profiles`
-- Interpretation: Any policy on the 5 financial tables not in the approved
-- Phase 16.4 list will cause Preflight 2 to abort (preventing policy conflicts).
-- ----------------------------------------------------------------------------
SELECT
    p.schemaname,
    p.tablename,
    p.policyname,
    p.permissive,
    p.roles,
    p.cmd,
    p.qual AS using_expression,
    p.with_check AS with_check_expression
FROM pg_catalog.pg_policies AS p
WHERE p.schemaname = 'public'
  AND p.tablename IN (
      'profiles',
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchants'
  )
ORDER BY p.tablename, p.policyname;


-- ----------------------------------------------------------------------------
-- Query 6: Conflicting or Unexpected Policy Name Check
-- Interpretation: Returns any policy name from Phase 16.4 attached to an
-- unexpected table, or any unexpected policy on the 5 target financial tables.
-- Expected result before Phase 16 migration: 0 rows (or review every row).
-- ----------------------------------------------------------------------------
SELECT
    p.schemaname,
    p.tablename,
    p.policyname,
    p.cmd,
    p.roles
FROM pg_catalog.pg_policies AS p
WHERE p.schemaname = 'public'
  AND (
      p.tablename IN ('customers', 'accounts', 'transactions', 'fraud_alerts', 'merchants')
      OR p.policyname IN (
          'p_customers_own_select',
          'p_customers_admin_select',
          'p_accounts_own_select',
          'p_accounts_admin_select',
          'p_transactions_own_select',
          'p_transactions_admin_select',
          'p_fraud_alerts_admin_select',
          'p_merchants_active_roles_select'
      )
  )
ORDER BY p.tablename, p.policyname;


-- ----------------------------------------------------------------------------
-- Query 7: Existing Triggers on the 5 Target Tables
-- Interpretation: Identifies triggers that may write to or read from these
-- tables under caller privileges (SECURITY INVOKER vs SECURITY DEFINER).
-- ----------------------------------------------------------------------------
SELECT
    t.event_object_schema AS table_schema,
    t.event_object_table AS table_name,
    t.trigger_name,
    t.action_timing,
    t.event_manipulation,
    t.action_statement
FROM information_schema.triggers AS t
WHERE t.event_object_schema = 'public'
  AND t.event_object_table IN (
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchants'
  )
ORDER BY t.event_object_table, t.trigger_name;


-- ----------------------------------------------------------------------------
-- Query 8: Helper Functions Referenced by Phase 16 & Related Public Functions
-- Interpretation: Verifies `public.is_admin()`, `public.is_active_user()`, and
-- `auth.uid()` exist, checks `prosecdef` / `proconfig` (`search_path`), and
-- inspects EXECUTE grants for `authenticated`, `anon`, and `PUBLIC`.
-- ----------------------------------------------------------------------------
SELECT
    n.nspname AS schema_name,
    p.proname AS function_name,
    pg_catalog.pg_get_userbyid(p.proowner) AS function_owner,
    p.prosecdef AS is_security_definer,
    p.proconfig AS function_config,
    pg_catalog.has_function_privilege('PUBLIC', p.oid, 'EXECUTE') AS public_can_execute,
    pg_catalog.has_function_privilege('anon', p.oid, 'EXECUTE') AS anon_can_execute,
    pg_catalog.has_function_privilege('authenticated', p.oid, 'EXECUTE') AS auth_can_execute
FROM pg_catalog.pg_proc AS p
JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace
WHERE (n.nspname = 'public' AND p.proname IN ('is_admin', 'is_active_user'))
   OR (n.nspname = 'auth' AND p.proname IN ('uid', 'role', 'jwt'))
ORDER BY n.nspname, p.proname;
