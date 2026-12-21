-- Phase 18.2: NEXUS Public RLS Policies & ATLAS Read-Only Aggregate Gateway
-- STATUS: DRAFT FOR OWNER REVIEW ONLY. Do NOT execute against remote Supabase without approval.
-- Depends on: Migrations 0001, 0002, 0003, and PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql

BEGIN;

-- 1. RLS policies for NEXUS runtime roles on the 5 financial tables (Phase 16 matrix)
DROP POLICY IF EXISTS p_nexus_customers_admin_select ON public.customers;
CREATE POLICY p_nexus_customers_admin_select ON public.customers
    FOR SELECT TO nexus_api_role, nexus_worker_role
    USING (agent_system.current_actor_role() = 'admin');

DROP POLICY IF EXISTS p_nexus_accounts_admin_select ON public.accounts;
CREATE POLICY p_nexus_accounts_admin_select ON public.accounts
    FOR SELECT TO nexus_api_role, nexus_worker_role
    USING (agent_system.current_actor_role() = 'admin');

DROP POLICY IF EXISTS p_nexus_transactions_admin_select ON public.transactions;
CREATE POLICY p_nexus_transactions_admin_select ON public.transactions
    FOR SELECT TO nexus_api_role, nexus_worker_role
    USING (agent_system.current_actor_role() = 'admin');

DROP POLICY IF EXISTS p_nexus_fraud_alerts_admin_select ON public.fraud_alerts;
CREATE POLICY p_nexus_fraud_alerts_admin_select ON public.fraud_alerts
    FOR SELECT TO nexus_api_role, nexus_worker_role
    USING (agent_system.current_actor_role() = 'admin');

DROP POLICY IF EXISTS p_nexus_merchants_select ON public.merchants;
CREATE POLICY p_nexus_merchants_select ON public.merchants
    FOR SELECT TO nexus_api_role, nexus_worker_role
    USING (agent_system.current_actor_role() IN ('admin', 'business_analyst'));

-- 2. Phase 18.2 / 18.3.1 ATLAS aggregate gateway budgets, audit, and functions
--    (aligned with src/agents/atlas/contracts.py)
-- SECURITY DEFINER is used solely to compute k-anonymized / non-PII aggregates for
-- admin and business_analyst without granting raw public.customers or public.transactions
-- SELECT access to business_analyst, and to enforce atomic per-actor hourly query budgets.
-- Search path is locked to '' and all inputs are validated. Zero PII or result rows are logged.
CREATE TABLE IF NOT EXISTS agent_system.atlas_query_budgets (
    actor_user_id UUID NOT NULL,
    window_bucket TIMESTAMPTZ NOT NULL,
    query_count INTEGER NOT NULL DEFAULT 0 CHECK (query_count >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (actor_user_id, window_bucket)
);

ALTER TABLE agent_system.atlas_query_budgets ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.atlas_query_budgets FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE agent_system.atlas_query_budgets FROM PUBLIC;

CREATE TABLE IF NOT EXISTS agent_system.atlas_query_audit (
    audit_id BIGSERIAL PRIMARY KEY,
    actor_user_id UUID NOT NULL,
    actor_role TEXT NOT NULL,
    function_name TEXT NOT NULL,
    query_fingerprint TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE agent_system.atlas_query_audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.atlas_query_audit FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE agent_system.atlas_query_audit FROM PUBLIC;

CREATE OR REPLACE FUNCTION agent_system.gw_get_merchant_analytics(
    p_category TEXT DEFAULT NULL,
    p_merchant_city TEXT DEFAULT NULL,
    p_start_date DATE DEFAULT NULL,
    p_end_date DATE DEFAULT NULL,
    p_limit INTEGER DEFAULT 50
)
RETURNS TABLE (
    merchant_id TEXT,
    merchant_name TEXT,
    category TEXT,
    total_volume NUMERIC,
    tx_count BIGINT
)
LANGUAGE plpgsql
SECURITY DEFINER
VOLATILE
SET search_path = ''
AS $$
DECLARE
    v_actor_id UUID := agent_system.current_actor_user_id();
    v_actor_role TEXT := agent_system.current_actor_role();
    v_query_count INTEGER;
BEGIN
    IF v_actor_id IS NULL
       OR v_actor_role NOT IN ('admin', 'business_analyst') THEN
        RAISE EXCEPTION 'Insufficient privilege for ATLAS merchant analytics.' USING ERRCODE = '42501';
    END IF;
    IF p_category IS NOT NULL AND char_length(btrim(p_category)) NOT BETWEEN 1 AND 64 THEN
        RAISE EXCEPTION 'category must be between 1 and 64 characters.';
    END IF;
    IF p_merchant_city IS NOT NULL AND char_length(btrim(p_merchant_city)) NOT BETWEEN 1 AND 64 THEN
        RAISE EXCEPTION 'merchant_city must be between 1 and 64 characters.';
    END IF;
    IF p_start_date IS NOT NULL AND p_end_date IS NOT NULL AND p_start_date > p_end_date THEN
        RAISE EXCEPTION 'start_date must not exceed end_date.';
    END IF;
    IF p_limit IS NULL OR p_limit < 1 OR p_limit > 200 THEN
        RAISE EXCEPTION 'limit must be between 1 and 200.';
    END IF;

    INSERT INTO agent_system.atlas_query_budgets (actor_user_id, window_bucket, query_count)
    VALUES (v_actor_id, date_trunc('hour', NOW()), 1)
    ON CONFLICT (actor_user_id, window_bucket)
    DO UPDATE SET
        query_count = agent_system.atlas_query_budgets.query_count + 1,
        updated_at = NOW()
    RETURNING query_count INTO v_query_count;

    IF v_query_count > 30 THEN
        RAISE EXCEPTION 'ATLAS hourly query budget exceeded for actor.' USING ERRCODE = '54000';
    END IF;

    INSERT INTO agent_system.atlas_query_audit (
        actor_user_id, actor_role, function_name, query_fingerprint
    )
    VALUES (
        v_actor_id,
        v_actor_role,
        'gw_get_merchant_analytics',
        md5(
            coalesce(p_category, '') || '|' || coalesce(p_merchant_city, '') || '|' ||
            coalesce(p_start_date::text, '') || '|' || coalesce(p_end_date::text, '') || '|' ||
            p_limit::text
        )
    );

    RETURN QUERY
    SELECT
        m.merchant_id::text,
        m.merchant_name::text,
        m.category::text,
        COALESCE(SUM(t.amount_inr), 0)::numeric AS total_volume,
        COUNT(t.transaction_id)::bigint AS tx_count
    FROM public.merchants AS m
    LEFT JOIN public.transactions AS t
        ON t.merchant_id = m.merchant_id
       AND (p_start_date IS NULL OR t.txn_datetime::date >= p_start_date)
       AND (p_end_date IS NULL OR t.txn_datetime::date <= p_end_date)
    WHERE (p_category IS NULL OR m.category = p_category)
      AND (p_merchant_city IS NULL OR m.merchant_city = p_merchant_city)
    GROUP BY m.merchant_id, m.merchant_name, m.category
    ORDER BY total_volume DESC, m.merchant_id ASC
    LIMIT p_limit;
END;
$$;

CREATE OR REPLACE FUNCTION agent_system.gw_get_customer_segments(
    p_segment_name TEXT DEFAULT NULL,
    p_start_date DATE DEFAULT NULL,
    p_end_date DATE DEFAULT NULL,
    p_min_cohort_size INTEGER DEFAULT 5
)
RETURNS TABLE (
    segment_name TEXT,
    customer_count BIGINT,
    avg_spend NUMERIC
)
LANGUAGE plpgsql
SECURITY DEFINER
VOLATILE
SET search_path = ''
AS $$
DECLARE
    v_actor_id UUID := agent_system.current_actor_user_id();
    v_actor_role TEXT := agent_system.current_actor_role();
    v_query_count INTEGER;
BEGIN
    IF v_actor_id IS NULL
       OR v_actor_role NOT IN ('admin', 'business_analyst') THEN
        RAISE EXCEPTION 'Insufficient privilege for ATLAS customer segmentation.' USING ERRCODE = '42501';
    END IF;
    IF p_segment_name IS NOT NULL AND char_length(btrim(p_segment_name)) NOT BETWEEN 1 AND 64 THEN
        RAISE EXCEPTION 'segment_name must be between 1 and 64 characters.';
    END IF;
    IF p_start_date IS NOT NULL AND p_end_date IS NOT NULL AND p_start_date > p_end_date THEN
        RAISE EXCEPTION 'start_date must not exceed end_date.';
    END IF;
    IF p_start_date IS NOT NULL AND p_end_date IS NOT NULL AND (p_end_date - p_start_date) < 6 THEN
        RAISE EXCEPTION 'Date window must span at least 7 days to reduce repeated-query inference.';
    END IF;
    IF p_min_cohort_size IS NULL OR p_min_cohort_size < 5 OR p_min_cohort_size > 1000 THEN
        RAISE EXCEPTION 'k-anonymity requires min_cohort_size between 5 and 1000.';
    END IF;

    INSERT INTO agent_system.atlas_query_budgets (actor_user_id, window_bucket, query_count)
    VALUES (v_actor_id, date_trunc('hour', NOW()), 1)
    ON CONFLICT (actor_user_id, window_bucket)
    DO UPDATE SET
        query_count = agent_system.atlas_query_budgets.query_count + 1,
        updated_at = NOW()
    RETURNING query_count INTO v_query_count;

    IF v_query_count > 30 THEN
        RAISE EXCEPTION 'ATLAS hourly query budget exceeded for actor.' USING ERRCODE = '54000';
    END IF;

    INSERT INTO agent_system.atlas_query_audit (
        actor_user_id, actor_role, function_name, query_fingerprint
    )
    VALUES (
        v_actor_id,
        v_actor_role,
        'gw_get_customer_segments',
        md5(
            coalesce(p_segment_name, '') || '|' ||
            coalesce(p_start_date::text, '') || '|' || coalesce(p_end_date::text, '') || '|' ||
            p_min_cohort_size::text
        )
    );

    RETURN QUERY
    SELECT
        c.segment::text AS segment_name,
        COUNT(DISTINCT c.customer_id)::bigint AS customer_count,
        ROUND(COALESCE(AVG(t.amount_inr), 0), 2)::numeric AS avg_spend
    FROM public.customers AS c
    LEFT JOIN public.transactions AS t
        ON t.customer_id = c.customer_id
       AND (p_start_date IS NULL OR t.txn_datetime::date >= p_start_date)
       AND (p_end_date IS NULL OR t.txn_datetime::date <= p_end_date)
    WHERE (p_segment_name IS NULL OR c.segment = p_segment_name)
    GROUP BY c.segment
    HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size
    ORDER BY customer_count DESC, c.segment ASC;
END;
$$;

REVOKE ALL ON FUNCTION agent_system.gw_get_merchant_analytics(TEXT, TEXT, DATE, DATE, INTEGER) FROM PUBLIC;
REVOKE ALL ON FUNCTION agent_system.gw_get_customer_segments(TEXT, DATE, DATE, INTEGER) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION agent_system.gw_get_merchant_analytics(TEXT, TEXT, DATE, DATE, INTEGER) TO nexus_api_role, nexus_worker_role;
GRANT EXECUTE ON FUNCTION agent_system.gw_get_customer_segments(TEXT, DATE, DATE, INTEGER) TO nexus_api_role, nexus_worker_role;

COMMIT;
