-- Rollback for Phase 19: Autonomous Agent Action Expansion

BEGIN;

DROP TABLE IF EXISTS agent_system.agent_dashboard_results;
DROP TABLE IF EXISTS agent_system.fraud_case_reviews;
DROP TABLE IF EXISTS agent_system.customer_verification_records;
DROP TABLE IF EXISTS agent_system.fraud_case_evidence;
DROP TABLE IF EXISTS agent_system.fraud_investigation_cases;

COMMIT;
