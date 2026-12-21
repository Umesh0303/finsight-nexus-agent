-- NEXUS Phase 18.2.2 — Explicit Rollback Draft for FinSight `public` RLS Policies
-- STATUS: DRAFT FOR OWNER REVIEW ONLY — DO NOT EXECUTE REMOTELY.
-- Drops ONLY the 5 Phase 18.2.2 `authenticated` policies on `public` without CASCADE and preserves all tables/data.
-- Preserves `public.profiles` policies and `ENABLE ROW LEVEL SECURITY` untouched.

BEGIN;

DROP POLICY IF EXISTS p_merchants_active_roles_select ON public.merchants;
DROP POLICY IF EXISTS p_fraud_alerts_admin_select ON public.fraud_alerts;
DROP POLICY IF EXISTS p_transactions_admin_select ON public.transactions;
DROP POLICY IF EXISTS p_accounts_admin_select ON public.accounts;
DROP POLICY IF EXISTS p_customers_admin_select ON public.customers;

COMMIT;
