-- NEXUS Phase 16.5 — FinSight `public` Schema Read-Only RLS Migration Draft (Option A)
-- STATUS: NO-GO / DRAFT FOR OWNER & DBA REVIEW ONLY — DO NOT EXECUTE REMOTELY.
--
-- Security & Safety Guarantees:
--   1. Preserves existing RLS, policies, triggers, functions, and privileges on
--      `public.profiles` untouched.
--   2. Uses ENABLE ROW LEVEL SECURITY (NOT FORCE ROW LEVEL SECURITY) on FinSight-owned
--      `public` tables so FinSight table-owner maintenance is not broken while PostgREST
--      `authenticated` / `anon` traffic is strictly RLS-enforced.
--   3. OWNER DECISION APPLIED: `risk_analyst` is EXPLICITLY DENIED access to
--      `customers`, `accounts`, `transactions`, `fraud_alerts`, and `merchants`.
--   4. Fail-closed Preflight 1 (Table + Column + Inherited Write/Reference/Trigger):
--      Aborts with RAISE EXCEPTION before touching ACLs if ANY table-level
--      (INSERT/UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER) or column-level
--      (INSERT/UPDATE/REFERENCES) grant exists for `PUBLIC`, `anon`, `authenticated`,
--      or any inherited parent role. Never silently revokes existing grants.
--   5. Fail-closed Preflight 2 (Normalized Policy Definition Validation):
--      Aborts with RAISE EXCEPTION on unexpected policies, wrong-table policy names,
--      or any policy whose cmd, permissive, roles, with_check, or normalized qual
--      expression differs from the approved definition (e.g., rejects `is_admin() OR true`
--      and rejects any `risk_analyst` reference). Note: normalized `pg_policies.qual`
--      comparison is structural/textual, not full SQL AST equivalence, and fails closed.

BEGIN;

-- ----------------------------------------------------------------------------
-- Preflight 1: Fail closed if ANY table-level (INSERT/UPDATE/DELETE/TRUNCATE/
-- REFERENCES/TRIGGER) OR column-level (INSERT/UPDATE/REFERENCES) privileges
-- exist for PUBLIC, anon, authenticated, or any inherited role.
-- ----------------------------------------------------------------------------
DO $$
DECLARE
    v_table_write_count INTEGER;
    v_col_write_count INTEGER;
BEGIN
    WITH RECURSIVE target_roles AS (
        SELECT r.oid, r.rolname::text AS role_name
        FROM pg_catalog.pg_roles r
        WHERE r.rolname IN ('anon', 'authenticated')
        UNION
        SELECT parent.oid, parent.rolname::text AS role_name
        FROM pg_catalog.pg_auth_members m
        JOIN target_roles tr ON tr.oid = m.member
        JOIN pg_catalog.pg_roles parent ON parent.oid = m.roleid
    ),
    checked_grantees AS (
        SELECT 'PUBLIC'::text AS grantee_name
        UNION
        SELECT role_name FROM target_roles
    )
    SELECT COUNT(*)
    INTO v_table_write_count
    FROM information_schema.table_privileges tp
    JOIN checked_grantees cg ON tp.grantee = cg.grantee_name
    WHERE tp.table_schema = 'public'
      AND tp.table_name IN ('customers', 'accounts', 'transactions', 'fraud_alerts', 'merchants')
      AND tp.privilege_type IN (
          'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'
      );

    IF v_table_write_count > 0 THEN
        RAISE EXCEPTION
            'Phase 16.5 preflight aborted: % existing table-level privilege(s) (INSERT/UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER) detected for PUBLIC/anon/authenticated or inherited roles. Reconcile via owner-approved ACL review before applying.',
            v_table_write_count;
    END IF;

    WITH RECURSIVE target_roles AS (
        SELECT r.oid, r.rolname::text AS role_name
        FROM pg_catalog.pg_roles r
        WHERE r.rolname IN ('anon', 'authenticated')
        UNION
        SELECT parent.oid, parent.rolname::text AS role_name
        FROM pg_catalog.pg_auth_members m
        JOIN target_roles tr ON tr.oid = m.member
        JOIN pg_catalog.pg_roles parent ON parent.oid = m.roleid
    ),
    checked_grantees AS (
        SELECT 'PUBLIC'::text AS grantee_name
        UNION
        SELECT role_name FROM target_roles
    )
    SELECT COUNT(*)
    INTO v_col_write_count
    FROM information_schema.column_privileges cp
    JOIN checked_grantees cg ON cp.grantee = cg.grantee_name
    WHERE cp.table_schema = 'public'
      AND cp.table_name IN ('customers', 'accounts', 'transactions', 'fraud_alerts', 'merchants')
      AND cp.privilege_type IN ('INSERT', 'UPDATE', 'REFERENCES');

    IF v_col_write_count > 0 THEN
        RAISE EXCEPTION
            'Phase 16.5 preflight aborted: % existing column-level privilege(s) (INSERT/UPDATE/REFERENCES) detected for PUBLIC/anon/authenticated or inherited roles.',
            v_col_write_count;
    END IF;
END
$$;

-- ----------------------------------------------------------------------------
-- Preflight 2: Fail closed on unexpected policies, wrong-table policy names,
-- or existing policies whose cmd, roles, permissive, qual, or with_check differ.
-- ----------------------------------------------------------------------------
DO $$
DECLARE
    v_unexpected_count INTEGER;
    v_wrong_table_count INTEGER;
    v_mismatch_count INTEGER;
BEGIN
    SELECT COUNT(*)
    INTO v_unexpected_count
    FROM pg_catalog.pg_policies p
    WHERE p.schemaname = 'public'
      AND p.tablename IN ('customers', 'accounts', 'transactions', 'fraud_alerts', 'merchants')
      AND (p.tablename, p.policyname) NOT IN (
          ('customers', 'p_customers_admin_select'),
          ('accounts', 'p_accounts_admin_select'),
          ('transactions', 'p_transactions_admin_select'),
          ('fraud_alerts', 'p_fraud_alerts_admin_select'),
          ('merchants', 'p_merchants_active_roles_select')
      );

    IF v_unexpected_count > 0 THEN
        RAISE EXCEPTION
            'Phase 16.5 preflight aborted: % unexpected RLS policy/policies found on target public tables.',
            v_unexpected_count;
    END IF;

    SELECT COUNT(*)
    INTO v_wrong_table_count
    FROM pg_catalog.pg_policies p
    WHERE p.schemaname = 'public'
      AND p.policyname IN (
          'p_customers_admin_select',
          'p_accounts_admin_select',
          'p_transactions_admin_select',
          'p_fraud_alerts_admin_select',
          'p_merchants_active_roles_select'
      )
      AND (p.tablename, p.policyname) NOT IN (
          ('customers', 'p_customers_admin_select'),
          ('accounts', 'p_accounts_admin_select'),
          ('transactions', 'p_transactions_admin_select'),
          ('fraud_alerts', 'p_fraud_alerts_admin_select'),
          ('merchants', 'p_merchants_active_roles_select')
      );

    IF v_wrong_table_count > 0 THEN
        RAISE EXCEPTION
            'Phase 16.5 preflight aborted: % expected policy name(s) attached to an unexpected table.',
            v_wrong_table_count;
    END IF;

    WITH normalized_policies AS (
        SELECT
            p.tablename,
            p.policyname,
            p.cmd,
            p.permissive,
            p.roles,
            p.with_check,
            lower(regexp_replace(btrim(coalesce(p.qual, '')), '\s+', ' ', 'g')) AS norm_qual
        FROM pg_catalog.pg_policies p
        WHERE p.schemaname = 'public'
          AND (p.tablename, p.policyname) IN (
              ('customers', 'p_customers_admin_select'),
              ('accounts', 'p_accounts_admin_select'),
              ('transactions', 'p_transactions_admin_select'),
              ('fraud_alerts', 'p_fraud_alerts_admin_select'),
              ('merchants', 'p_merchants_active_roles_select')
          )
    )
    SELECT COUNT(*)
    INTO v_mismatch_count
    FROM normalized_policies np
    WHERE np.cmd <> 'SELECT'
       OR np.permissive <> 'PERMISSIVE'
       OR np.roles <> ARRAY['authenticated']::name[]
       OR np.with_check IS NOT NULL
       OR np.norm_qual LIKE '%risk_analyst%'
       OR np.norm_qual LIKE '%''customer''%'
       OR np.norm_qual = 'true'
       OR np.norm_qual LIKE '%or true%'
       OR (
           np.policyname IN (
               'p_customers_admin_select',
               'p_accounts_admin_select',
               'p_transactions_admin_select',
               'p_fraud_alerts_admin_select'
           )
           AND np.norm_qual NOT IN (
               'is_admin()',
               '(is_admin())',
               'public.is_admin()',
               '(public.is_admin())'
           )
       )
       OR (
           np.policyname = 'p_merchants_active_roles_select'
           AND (
               np.norm_qual NOT LIKE '%is_admin()%'
               OR np.norm_qual NOT LIKE '%is_active_user()%'
               OR np.norm_qual NOT LIKE '%''business_analyst''%'
               OR np.norm_qual LIKE '%''customer''%'
           )
       );

    IF v_mismatch_count > 0 THEN
        RAISE EXCEPTION
            'Phase 16.5 preflight aborted: % existing policy/policies differ from the approved definition.',
            v_mismatch_count;
    END IF;
END
$$;

-- Enable RLS (without FORCE) on all five non-profile FinSight tables
ALTER TABLE public.customers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fraud_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.merchants ENABLE ROW LEVEL SECURITY;

-- Enforce least-privilege read-only access (including revoking REFERENCES & TRIGGER)
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.customers FROM PUBLIC, anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.accounts FROM PUBLIC, anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.transactions FROM PUBLIC, anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.fraud_alerts FROM PUBLIC, anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.merchants FROM PUBLIC, anon, authenticated;

REVOKE SELECT ON public.customers FROM PUBLIC, anon;
REVOKE SELECT ON public.accounts FROM PUBLIC, anon;
REVOKE SELECT ON public.transactions FROM PUBLIC, anon;
REVOKE SELECT ON public.fraud_alerts FROM PUBLIC, anon;
REVOKE SELECT ON public.merchants FROM PUBLIC, anon;

GRANT SELECT ON public.customers TO authenticated;
GRANT SELECT ON public.accounts TO authenticated;
GRANT SELECT ON public.transactions TO authenticated;
GRANT SELECT ON public.fraud_alerts TO authenticated;
GRANT SELECT ON public.merchants TO authenticated;

-- ----------------------------------------------------------------------------
-- Idempotent Policy Creation (Risk Analyst, Customer, Unassigned explicitly DENIED on all 5 tables)
-- ----------------------------------------------------------------------------
DO $$
BEGIN
    -- 1. public.customers (Admin ONLY)
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_policies
        WHERE schemaname = 'public' AND tablename = 'customers'
          AND policyname = 'p_customers_admin_select'
    ) THEN
        CREATE POLICY p_customers_admin_select ON public.customers
            FOR SELECT
            TO authenticated
            USING (public.is_admin());
    END IF;

    -- 2. public.accounts (Admin ONLY)
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_policies
        WHERE schemaname = 'public' AND tablename = 'accounts'
          AND policyname = 'p_accounts_admin_select'
    ) THEN
        CREATE POLICY p_accounts_admin_select ON public.accounts
            FOR SELECT
            TO authenticated
            USING (public.is_admin());
    END IF;

    -- 3. public.transactions (Admin ONLY)
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_policies
        WHERE schemaname = 'public' AND tablename = 'transactions'
          AND policyname = 'p_transactions_admin_select'
    ) THEN
        CREATE POLICY p_transactions_admin_select ON public.transactions
            FOR SELECT
            TO authenticated
            USING (public.is_admin());
    END IF;

    -- 4. public.fraud_alerts (Admin ONLY)
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_policies
        WHERE schemaname = 'public' AND tablename = 'fraud_alerts'
          AND policyname = 'p_fraud_alerts_admin_select'
    ) THEN
        CREATE POLICY p_fraud_alerts_admin_select ON public.fraud_alerts
            FOR SELECT
            TO authenticated
            USING (public.is_admin());
    END IF;

    -- 5. public.merchants (Approved non-PII catalog: active admin and business_analyst ONLY)
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_policies
        WHERE schemaname = 'public' AND tablename = 'merchants'
          AND policyname = 'p_merchants_active_roles_select'
    ) THEN
        CREATE POLICY p_merchants_active_roles_select ON public.merchants
            FOR SELECT
            TO authenticated
            USING (
                public.is_admin()
                OR (
                    public.is_active_user()
                    AND EXISTS (
                        SELECT 1
                        FROM public.profiles AS p
                        WHERE p.id = auth.uid()
                          AND p.role::text = 'business_analyst'
                    )
                )
            );
    END IF;
END
$$;

COMMIT;
