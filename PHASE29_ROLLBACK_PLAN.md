# Phase 29 — Rollback Plan (`0009`)

If `migrations/0009_phase29_atlas_live_aggregate_gateway.sql` must be reverted:

1. Ensure `ENABLE_LIVE_AGENT_DATA=false` in Render / runtime configuration so no application path invokes `agent_system.gw_get_merchant_analytics` or `agent_system.gw_get_customer_segments`.
2. Execute `migrations/rollback_0009_phase29_atlas_live_aggregate_gateway.sql` in Supabase SQL Editor:
   - Drops `agent_system.gw_get_customer_segments(TEXT, DATE, DATE, INTEGER)`.
   - Drops `agent_system.gw_get_merchant_analytics(TEXT, TEXT, DATE, DATE, INTEGER)`.
   - Drops `agent_system.atlas_query_audit`.
   - Drops `agent_system.atlas_query_budgets`.
3. **Impact:** Non-cascading; does not affect `0001`–`0008`, `agent_tasks`, `fraud_investigation_cases`, `agent_dashboard_results`, or any `public.*` tables. Only `atlas_query_budgets` and `atlas_query_audit` data is removed.
