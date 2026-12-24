-- Phase 19: Autonomous Agent Action Expansion
-- Local SQL migration draft for fraud case management & ATLAS dashboard persistence.
-- Depends on: 0001_milestone1_agent_system_core.sql, 0002_milestone2_runtime_roles_and_rls.sql
-- DO NOT execute against remote Supabase without explicit owner review.

BEGIN;

CREATE TABLE IF NOT EXISTS agent_system.fraud_investigation_cases (
    case_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    transaction_id TEXT,
    alert_id TEXT,
    investigation_id TEXT,
    status TEXT NOT NULL CHECK (
        status IN (
            'DETECTED',
            'INVESTIGATING',
            'PENDING_REVIEW',
            'PENDING_CUSTOMER_VERIFICATION',
            'CONFIRMED_FRAUD',
            'NOT_FRAUD',
            'ESCALATED',
            'CLOSED'
        )
    ),
    risk_level TEXT NOT NULL CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    risk_score NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
    sherlock_summary TEXT NOT NULL DEFAULT '',
    suspicious_indicators JSONB NOT NULL DEFAULT '[]'::jsonb,
    customer_verification_status TEXT NOT NULL DEFAULT 'NOT_REQUESTED',
    data_source TEXT NOT NULL DEFAULT 'synthetic_fixture',
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    reviewed_at TIMESTAMPTZ,
    audit_history JSONB NOT NULL DEFAULT '[]'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_fraud_cases_customer_updated
    ON agent_system.fraud_investigation_cases (customer_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_fraud_cases_status_updated
    ON agent_system.fraud_investigation_cases (status, updated_at DESC);

CREATE TABLE IF NOT EXISTS agent_system.fraud_case_evidence (
    evidence_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES agent_system.fraud_investigation_cases(case_id) ON DELETE CASCADE,
    evidence_ref TEXT NOT NULL,
    indicator_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_fraud_case_evidence_case_id
    ON agent_system.fraud_case_evidence (case_id);

CREATE TABLE IF NOT EXISTS agent_system.customer_verification_records (
    verification_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES agent_system.fraud_investigation_cases(case_id) ON DELETE CASCADE,
    customer_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'NOT_REQUESTED',
            'PENDING',
            'CONFIRMED_LEGITIMATE',
            'CONFIRMED_UNAUTHORIZED',
            'UNREACHABLE'
        )
    ),
    outcome_notes TEXT NOT NULL DEFAULT '',
    recorded_by UUID NOT NULL,
    recorded_by_role TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_customer_verifications_case_id
    ON agent_system.customer_verification_records (case_id, recorded_at ASC);

CREATE TABLE IF NOT EXISTS agent_system.fraud_case_reviews (
    review_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES agent_system.fraud_investigation_cases(case_id) ON DELETE CASCADE,
    reviewer_id UUID NOT NULL,
    reviewer_role TEXT NOT NULL CHECK (reviewer_role IN ('admin', 'risk_analyst')),
    decision TEXT NOT NULL CHECK (
        decision IN (
            'CONFIRM_FRAUD',
            'MARK_NOT_FRAUD',
            'REQUEST_CUSTOMER_VERIFICATION',
            'REQUEST_FURTHER_INVESTIGATION',
            'ESCALATE',
            'CLOSE'
        )
    ),
    decision_reason TEXT NOT NULL,
    evidence_references JSONB NOT NULL DEFAULT '[]'::jsonb,
    idempotency_key TEXT,
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (case_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_fraud_case_reviews_case_id
    ON agent_system.fraud_case_reviews (case_id, reviewed_at ASC);

CREATE TABLE IF NOT EXISTS agent_system.agent_dashboard_results (
    dashboard_id TEXT PRIMARY KEY,
    generated_by UUID NOT NULL,
    generated_by_role TEXT NOT NULL CHECK (generated_by_role IN ('admin', 'business_analyst')),
    title TEXT NOT NULL,
    data_source TEXT NOT NULL,
    dashboard_payload JSONB NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_agent_dashboards_generated_by
    ON agent_system.agent_dashboard_results (generated_by, generated_at DESC);

ALTER TABLE agent_system.fraud_investigation_cases ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.fraud_investigation_cases FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.fraud_case_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.fraud_case_evidence FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.customer_verification_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.customer_verification_records FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.fraud_case_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.fraud_case_reviews FORCE ROW LEVEL SECURITY;

ALTER TABLE agent_system.agent_dashboard_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_system.agent_dashboard_results FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE agent_system.fraud_investigation_cases FROM PUBLIC;
REVOKE ALL ON TABLE agent_system.fraud_case_evidence FROM PUBLIC;
REVOKE ALL ON TABLE agent_system.customer_verification_records FROM PUBLIC;
REVOKE ALL ON TABLE agent_system.fraud_case_reviews FROM PUBLIC;
REVOKE ALL ON TABLE agent_system.agent_dashboard_results FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON TABLE agent_system.fraud_investigation_cases FROM anon';
        EXECUTE 'REVOKE ALL ON TABLE agent_system.fraud_case_evidence FROM anon';
        EXECUTE 'REVOKE ALL ON TABLE agent_system.customer_verification_records FROM anon';
        EXECUTE 'REVOKE ALL ON TABLE agent_system.fraud_case_reviews FROM anon';
        EXECUTE 'REVOKE ALL ON TABLE agent_system.agent_dashboard_results FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'REVOKE ALL ON TABLE agent_system.fraud_investigation_cases FROM authenticated';
        EXECUTE 'REVOKE ALL ON TABLE agent_system.fraud_case_evidence FROM authenticated';
        EXECUTE 'REVOKE ALL ON TABLE agent_system.customer_verification_records FROM authenticated';
        EXECUTE 'REVOKE ALL ON TABLE agent_system.fraud_case_reviews FROM authenticated';
        EXECUTE 'REVOKE ALL ON TABLE agent_system.agent_dashboard_results FROM authenticated';
    END IF;
END
$$;

-- Fail-closed RLS policies reusing Milestone 2 transaction-local actor helpers
DROP POLICY IF EXISTS p_fraud_cases_all ON agent_system.fraud_investigation_cases;
CREATE POLICY p_fraud_cases_all ON agent_system.fraud_investigation_cases
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() IN ('admin', 'risk_analyst')
    )
    WITH CHECK (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() IN ('admin', 'risk_analyst')
    );

DROP POLICY IF EXISTS p_fraud_evidence_all ON agent_system.fraud_case_evidence;
CREATE POLICY p_fraud_evidence_all ON agent_system.fraud_case_evidence
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() IN ('admin', 'risk_analyst')
    )
    WITH CHECK (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() IN ('admin', 'risk_analyst')
    );

DROP POLICY IF EXISTS p_customer_verifications_all ON agent_system.customer_verification_records;
CREATE POLICY p_customer_verifications_all ON agent_system.customer_verification_records
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() IN ('admin', 'risk_analyst')
    )
    WITH CHECK (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() IN ('admin', 'risk_analyst')
    );

DROP POLICY IF EXISTS p_fraud_reviews_all ON agent_system.fraud_case_reviews;
CREATE POLICY p_fraud_reviews_all ON agent_system.fraud_case_reviews
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() IN ('admin', 'risk_analyst')
    )
    WITH CHECK (
        (
            agent_system.current_actor_is_worker()
            OR agent_system.current_actor_role() IN ('admin', 'risk_analyst')
        )
        AND reviewer_role IN ('admin', 'risk_analyst')
    );

DROP POLICY IF EXISTS p_agent_dashboards_all ON agent_system.agent_dashboard_results;
CREATE POLICY p_agent_dashboards_all ON agent_system.agent_dashboard_results
    FOR ALL
    USING (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR (
            agent_system.current_actor_role() = 'business_analyst'
            AND generated_by = agent_system.current_actor_user_id()
        )
    )
    WITH CHECK (
        agent_system.current_actor_is_worker()
        OR agent_system.current_actor_role() = 'admin'
        OR (
            agent_system.current_actor_role() = 'business_analyst'
            AND generated_by = agent_system.current_actor_user_id()
        )
    );

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_api_role') THEN
        GRANT SELECT, INSERT, UPDATE ON TABLE agent_system.fraud_investigation_cases TO nexus_api_role;
        GRANT SELECT, INSERT ON TABLE agent_system.fraud_case_evidence TO nexus_api_role;
        GRANT SELECT, INSERT ON TABLE agent_system.customer_verification_records TO nexus_api_role;
        GRANT SELECT, INSERT ON TABLE agent_system.fraud_case_reviews TO nexus_api_role;
        GRANT SELECT, INSERT, UPDATE ON TABLE agent_system.agent_dashboard_results TO nexus_api_role;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_worker_role') THEN
        GRANT SELECT, INSERT, UPDATE ON TABLE agent_system.fraud_investigation_cases TO nexus_worker_role;
        GRANT SELECT, INSERT ON TABLE agent_system.fraud_case_evidence TO nexus_worker_role;
        GRANT SELECT, INSERT ON TABLE agent_system.customer_verification_records TO nexus_worker_role;
        GRANT SELECT, INSERT ON TABLE agent_system.fraud_case_reviews TO nexus_worker_role;
        GRANT SELECT, INSERT, UPDATE ON TABLE agent_system.agent_dashboard_results TO nexus_worker_role;
    END IF;
END
$$;

COMMIT;
