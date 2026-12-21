-- Phase 18.2: Rollback NEXUS-specific RLS policies and SELECT grants on FinSight public financial tables
-- Does NOT drop tables, triggers, or pre-existing FinSight policies.

BEGIN;

DROP POLICY IF EXISTS p_nexus_customers_admin_select ON public.customers;
DROP POLICY IF EXISTS p_nexus_accounts_admin_select ON public.accounts;
DROP POLICY IF EXISTS p_nexus_transactions_admin_select ON public.transactions;
DROP POLICY IF EXISTS p_nexus_fraud_alerts_admin_select ON public.fraud_alerts;
DROP POLICY IF EXISTS p_nexus_merchants_select ON public.merchants;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_api_role') THEN
        REVOKE SELECT ON public.customers, public.accounts, public.transactions,
            public.fraud_alerts, public.merchants FROM nexus_api_role;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_worker_role') THEN
        REVOKE SELECT ON public.customers, public.accounts, public.transactions,
            public.fraud_alerts, public.merchants FROM nexus_worker_role;
    END IF;
END
$$;

COMMIT;
