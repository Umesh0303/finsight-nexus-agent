-- Phase 15 / Milestone 3: Read-Only Trusted Data Gateway Functions (agent_system)
-- STATUS: NO-GO / DRAFT — BLOCKED ON MISSING FINANCIAL TABLE RLS POLICIES & RUNTIME ROLES.
-- NOTE: FOR OWNER REVIEW ONLY. Do NOT execute until:
--   1. Explicit RLS policies (pg_policies) are designed, reviewed, and applied for:
--      public.customers, public.accounts, public.transactions, public.fraud_alerts, public.merchants
--      (currently RLS is enabled with ZERO policies on those 5 tables -> default-deny).
--   2. Least-privilege runtime roles (nexus_api_role, nexus_worker_role) & SELECT grants
--      are reviewed and approved.
--
-- Verified FinSight Supabase columns applied here (no unverified/fabricated columns):
--   - public.accounts: account_id, customer_id, account_type, branch_city, open_date, status, currency
--     (NOTE: `balance` column does NOT exist on public.accounts)
--   - public.transactions: transaction_id, customer_id, account_id, txn_datetime, amount_inr,
--     txn_type, category, merchant_id, payment_method, device_type, city, status,
--     is_international, is_flagged
--   - public.fraud_alerts: alert_id, transaction_id, customer_id, alert_date, fraud_type,
--     rule_triggered, alert_status, assigned_analyst_id, resolved_date, loss_amount_inr
--   - public.merchant_metrics & public.customer_segments DO NOT EXIST.
--
-- Uses SECURITY INVOKER so existing public-table RLS policies are strictly preserved (no BYPASSRLS).

BEGIN;

CREATE OR REPLACE FUNCTION agent_system.gw_get_account_balances(target_customer_id TEXT)
RETURNS TABLE (
    account_id TEXT,
    customer_id TEXT,
    account_type TEXT,
    branch_city TEXT,
    open_date DATE,
    currency TEXT,
    status TEXT
)
LANGUAGE sql
SECURITY INVOKER
STABLE
SET search_path = ''
AS $$
    SELECT a.account_id::text, a.customer_id::text, a.account_type::text,
           a.branch_city::text, a.open_date, a.currency::text, a.status::text
    FROM public.accounts AS a
    WHERE a.customer_id = target_customer_id
      AND agent_system.current_actor_role() = 'admin'
    LIMIT 100;
$$;

CREATE OR REPLACE FUNCTION agent_system.gw_get_transaction_history(target_customer_id TEXT)
RETURNS TABLE (
    transaction_id TEXT,
    customer_id TEXT,
    account_id TEXT,
    merchant_id TEXT,
    amount NUMERIC,
    amount_inr NUMERIC,
    txn_type TEXT,
    currency TEXT,
    category TEXT,
    "timestamp" TIMESTAMPTZ,
    status TEXT,
    is_international BIGINT,
    is_flagged BIGINT
)
LANGUAGE sql
SECURITY INVOKER
STABLE
SET search_path = ''
AS $$
    SELECT t.transaction_id::text, t.customer_id::text, t.account_id::text,
           t.merchant_id::text, t.amount_inr AS amount, t.amount_inr,
           t.txn_type::text, 'INR'::text AS currency, t.category::text,
           t.txn_datetime AS "timestamp", t.status::text,
           t.is_international, t.is_flagged
    FROM public.transactions AS t
    WHERE t.customer_id = target_customer_id
      AND agent_system.current_actor_role() = 'admin'
    ORDER BY t.txn_datetime DESC
    LIMIT 100;
$$;

CREATE OR REPLACE FUNCTION agent_system.gw_get_fraud_alerts(target_customer_id TEXT)
RETURNS TABLE (
    alert_id TEXT,
    customer_id TEXT,
    transaction_id TEXT,
    fraud_type TEXT,
    rule_triggered TEXT,
    alert_status TEXT,
    loss_amount_inr NUMERIC,
    alert_date TIMESTAMPTZ
)
LANGUAGE sql
SECURITY INVOKER
STABLE
SET search_path = ''
AS $$
    SELECT f.alert_id::text, f.customer_id::text, f.transaction_id::text,
           f.fraud_type::text, f.rule_triggered::text, f.alert_status::text,
           f.loss_amount_inr, f.alert_date
    FROM public.fraud_alerts AS f
    WHERE f.customer_id = target_customer_id
      AND agent_system.current_actor_role() = 'admin'
    ORDER BY f.alert_date DESC
    LIMIT 100;
$$;

REVOKE ALL ON FUNCTION agent_system.gw_get_account_balances(TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION agent_system.gw_get_transaction_history(TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION agent_system.gw_get_fraud_alerts(TEXT) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION agent_system.gw_get_account_balances(TEXT) TO nexus_api_role, nexus_worker_role;
GRANT EXECUTE ON FUNCTION agent_system.gw_get_transaction_history(TEXT) TO nexus_api_role, nexus_worker_role;
GRANT EXECUTE ON FUNCTION agent_system.gw_get_fraud_alerts(TEXT) TO nexus_api_role, nexus_worker_role;

-- Read-only SELECT grants for NEXUS runtime roles (RLS remains enforced on public tables)
GRANT SELECT ON public.customers TO nexus_api_role, nexus_worker_role;
GRANT SELECT ON public.accounts TO nexus_api_role, nexus_worker_role;
GRANT SELECT ON public.transactions TO nexus_api_role, nexus_worker_role;
GRANT SELECT ON public.fraud_alerts TO nexus_api_role, nexus_worker_role;
GRANT SELECT ON public.merchants TO nexus_api_role, nexus_worker_role;

COMMIT;
