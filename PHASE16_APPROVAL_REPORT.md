# Phase 16.4 — Final RLS & Read-Only Access Approval Report

**Phase 16 Outcome:** **TECHNICALLY COMPLETE — OWNER AUDIT PENDING**  
**Migration Decisions:**
- **`PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`:** **NO-GO PENDING QUERIES 2–8** *(Required to reconcile Query 1's live `anon`/`authenticated` `ALL` grants after confirming no FinSight app/trigger dependency breaks).*
- **`PHASE16_RLS_MIGRATION_DRAFT.sql`:** **NO-GO PENDING REAL SUPABASE AUDIT** *(Isolated PostgreSQL 18.6 tests **PASSED** including `REFERENCES`/`TRIGGER` preflight and `is_admin() OR true` rejection; Preflight 1 intentionally aborts on live Supabase until Query 1 grants are reconciled).*
- **Migration `0003` (`0003_milestone3_readonly_data_gateway.sql`):** **NO-GO** *(Remains blocked until Phase 16 RLS is approved/applied to Supabase and live integration tests pass).*

---

## 1. Final Proposed Policy Inventory (`PHASE16_RLS_MIGRATION_DRAFT.sql`)

| Policy Name | Table | Intended Role | Records Exposed | Security Assumptions |
|---|---|---|---|---|
| `p_customers_own_select` | `public.customers` | `authenticated` (`customer`) | Own `customer_id` row only | `auth.uid()` verified by PostgREST; `public.is_active_user()` true; `profiles.customer_id` trusted `TEXT`. |
| `p_customers_admin_select` | `public.customers` | `authenticated` (`admin`) | All `customers` rows (read-only) | `public.is_admin()` (`SECURITY DEFINER`, `search_path = public, pg_temp`). `risk_analyst` **DENIED**. |
| `p_accounts_own_select` | `public.accounts` | `authenticated` (`customer`) | Own `customer_id` accounts only | Same as `p_customers_own_select`; no `balance` column exists. |
| `p_accounts_admin_select` | `public.accounts` | `authenticated` (`admin`) | All `accounts` rows (read-only) | `public.is_admin()`. `risk_analyst` **DENIED**. |
| `p_transactions_own_select` | `public.transactions` | `authenticated` (`customer`) | Own `customer_id` transactions only | Same as `p_customers_own_select`. |
| `p_transactions_admin_select` | `public.transactions` | `authenticated` (`admin`) | All `transactions` rows (read-only) | `public.is_admin()`. `risk_analyst` **DENIED**. |
| `p_fraud_alerts_admin_select` | `public.fraud_alerts` | `authenticated` (`admin`) | All `fraud_alerts` rows (read-only) | `customer`, `risk_analyst`, `business_analyst`, `unassigned`, `anon` **DENIED**. |
| `p_merchants_active_roles_select` | `public.merchants` | `authenticated` (`admin`, `business_analyst`, `customer`) | Non-PII merchant catalog | `risk_analyst`, `unassigned`, `anon` **DENIED**. |
