-- Rollback for Phase 29: Remove ATLAS Live Aggregate Gateway objects

BEGIN;

DROP FUNCTION IF EXISTS agent_system.gw_get_customer_segments(TEXT, DATE, DATE, INTEGER);
DROP FUNCTION IF EXISTS agent_system.gw_get_merchant_analytics(TEXT, TEXT, DATE, DATE, INTEGER);
DROP TABLE IF EXISTS agent_system.atlas_query_audit;
DROP TABLE IF EXISTS agent_system.atlas_query_budgets;

COMMIT;
