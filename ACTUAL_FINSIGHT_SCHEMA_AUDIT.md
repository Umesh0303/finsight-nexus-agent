# Actual FinSight Supabase Schema Audit — Phase 15

**Audit Date:** 2026-12-18  
**Source of Truth:** Complete `finsight_remaining_schema_evidence` supplied in Phase 15.

---

## 1. Verified Table & Column Inventory (`public` Schema)

| Table | Exists? | Verified Columns & Types |
|---|---|---|
| `public.profiles` | **YES** | `id UUID` (FK → `auth.users.id`), `display_name TEXT`, `full_name TEXT`, `email TEXT`, `role app_user_role`, `account_status app_account_status`, `status TEXT`, `auth_provider TEXT`, `customer_id TEXT`, timestamps |
| `public.customers` | **YES** | `customer_id TEXT`, `full_name TEXT`, `gender TEXT`, `date_of_birth DATE`, `age_band TEXT`, `city TEXT`, `state TEXT`, `pincode BIGINT`, `occupation TEXT`, `income_band TEXT`, `segment TEXT`, `kyc_status TEXT`, `customer_since DATE`, `is_active BIGINT` |
| `public.accounts` | **YES** | `account_id TEXT`, `customer_id TEXT` (FK → `customers.customer_id`), `account_type TEXT`, `branch_city TEXT`, `open_date DATE`, `status TEXT`, `currency TEXT` |
| `public.transactions` | **YES** | `transaction_id TEXT`, `customer_id TEXT` (FK → `customers.customer_id`), `account_id TEXT` (FK → `accounts.account_id`), `txn_datetime TIMESTAMPTZ`, `amount_inr NUMERIC`, `txn_type TEXT`, `category TEXT`, `merchant_id TEXT` (FK → `merchants.merchant_id`), `payment_method TEXT`, `device_type TEXT`, `city TEXT`, `status TEXT`, `is_international BIGINT`, `is_flagged BIGINT` |
| `public.fraud_alerts` | **YES** | `alert_id TEXT`, `transaction_id TEXT` (FK → `transactions.transaction_id`), `customer_id TEXT` (FK → `customers.customer_id`), `alert_date TIMESTAMPTZ`, `fraud_type TEXT`, `rule_triggered TEXT`, `alert_status TEXT`, `assigned_analyst_id TEXT`, `resolved_date DATE`, `loss_amount_inr NUMERIC` |
| `public.merchants` | **YES** | `merchant_id TEXT`, `merchant_name TEXT`, `category TEXT`, `merchant_city TEXT` |
| `public.merchant_metrics` | **NO** | *Does not exist* |
| `public.customer_segments` | **NO** | *Does not exist* |

---

## 2. Critical Schema Mismatches Found & Fixed

1. **`public.accounts` has NO `balance` column:** Removed `a.balance` from `0003` and `_ALLOWED_COLUMNS` in `PostgresReadOnlyToolSource`.
2. **`public.transactions` uses `txn_datetime` and `amount_inr` (no `created_at` or `currency`):** Updated `0003` to `t.txn_datetime AS "timestamp"` and `t.amount_inr` (`'INR'::text AS currency`).
3. **`public.fraud_alerts` uses `fraud_type`, `rule_triggered`, `alert_status`, `alert_date`, `loss_amount_inr` (no `severity`, `indicator_type`, `status`, `created_at`):** Updated `0003` and `_ALLOWED_COLUMNS` accordingly.
4. **All customer/account/transaction IDs are `TEXT` (`CUST-xxxx`, etc.), never `UUID`:** Removed all `UUID` casts on `customer_id`, `account_id`, and `transaction_id` in `0003` and `PostgresReadOnlyToolSource`.
5. **`public.merchant_metrics` & `public.customer_segments` do NOT exist:** Removed from `0003`, `rollback_agent_system.sql`, `ALLOWED_RESOURCES`, and disabled live execution (`UnsupportedLiveAnalyticsError` → HTTP `501`, zero synthetic fallback).

---

## 3. Verified RLS & Helper Functions

- **`public.profiles`:** 4 policies (`is_admin()`, `auth.uid() = id`, `auth.uid() = id AND is_active_user()`).
- **`public.customers`, `public.accounts`, `public.transactions`, `public.fraud_alerts`, `public.merchants`:** RLS enabled, **ZERO policies exist** → **BLOCKER** (default-deny blocks all non-bypassing queries until an approved RLS migration is applied).
- **Helper Functions:** `public.is_admin()` and `public.is_active_user()` are `SECURITY DEFINER` with `search_path = public, pg_temp`, checking `auth.uid()` and active/admin status in `public.profiles`.
