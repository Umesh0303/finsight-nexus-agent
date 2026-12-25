# Phase 29.1 — Staging Readiness Checklist (`0009`)

## 1. Preconditions & Required Live Checks
1. Confirm `0001`, `0002`, `0006`, `0007`, and `0008` are applied in Supabase (`14` tables in `agent_system`).
2. Confirm `public.merchants(merchant_id, merchant_name, category, merchant_city)`, `public.customers(customer_id, segment)`, and `public.transactions(transaction_id, customer_id, merchant_id, txn_datetime, amount_inr)` exist.
3. Confirm `nexus_api_role`, `nexus_worker_role`, `nexus_api_login`, and `nexus_worker_login` are `NOSUPERUSER` and `NOBYPASSRLS`.

## 2. Execution & Verification Sequence
1. Run `migrations/0009_phase29_atlas_live_aggregate_gateway.sql` in Supabase SQL Editor as `postgres`.
2. Run `phase29_atlas_verify.sql` and verify all 5 read-only queries.

## 3. Checks Still Requiring a Real Staging Database (`NOT EXECUTED` Locally)
- `test_staging_atlas_gw_functions_placeholder` (and live execution of `gw_get_merchant_analytics` / `gw_get_customer_segments` as `nexus_api_login`): **NOT EXECUTED** (`NEXUS_TEST_DATABASE_URL` not configured locally).
- Live verification of:
  - Unauthorized roles (`risk_analyst`, `customer`, `NULL`) raising `42501`.
  - Cohort `< 5` suppression (`HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size`).
  - One-sided & `< 7`-day date-window rejection.
  - 31st query within 1 hour raising `54000`.
  - `atlas_query_audit` insertion and `admin`-only `SELECT`.
  - Transaction-local `set_config(..., true)` cleanup across pooled connections.

## 4. Rollback Decision Criteria
Execute `migrations/rollback_0009_phase29_atlas_live_aggregate_gateway.sql` immediately if `phase29_atlas_verify.sql` reports unexpected `PUBLIC`/`anon`/`authenticated` grants, missing `FORCE RLS`, or broken `gw_get_*` schema references.
