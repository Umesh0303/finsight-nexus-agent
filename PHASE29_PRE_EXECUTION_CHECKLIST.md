# Phase 29 — Pre-Execution Checklist (`0009`)

1. Confirm `0001`, `0002`, `0006`, `0007`, and `0008` are applied in Supabase (`14` tables in `agent_system`).
2. Confirm `public.merchants` contains `merchant_id`, `merchant_name`, `category`, `merchant_city`.
3. Confirm `public.customers` contains `customer_id`, `segment`.
4. Confirm `public.transactions` contains `transaction_id`, `customer_id`, `merchant_id`, `txn_datetime`, `amount_inr`.
5. Confirm Supabase PITR or manual backup is current.
6. Execute `migrations/0009_phase29_atlas_live_aggregate_gateway.sql` in Supabase SQL Editor as `postgres`.
7. Execute `phase29_atlas_verify.sql` (read-only) and confirm:
   - Both `gw_get_*` functions are `security_definer = true` with `search_path = ''`.
   - `EXECUTE` granted only to `nexus_api_role` and `nexus_worker_role`.
   - `atlas_query_budgets` & `atlas_query_audit` have `rls_enabled = true` and `rls_forced = true`.
   - Zero `PUBLIC`/`anon`/`authenticated` grants and zero direct DML grants for runtime roles.
8. Keep `ENABLE_LIVE_AGENT_DATA=false` and `PERSISTENCE_BACKEND=memory` until backend Python integration & live staging tests are approved.
