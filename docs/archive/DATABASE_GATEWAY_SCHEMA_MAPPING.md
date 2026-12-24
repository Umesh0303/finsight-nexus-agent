# Database Gateway Schema Mapping & Agent Capability Assessment — NEXUS Phase 15

## 1. Agent Tool & Capability Matrix

| Agent | Tool / Capability | Actual `public` Source | Verified Columns Mapped | Schema / Contract Notes | Allowed Roles | Decision |
|---|---|---|---|---|---|---|
| **FINN** | `get_account_balances` (`gw_get_account_balances(TEXT)`) | `public.accounts` | `account_id`, `customer_id`, `account_type`, `branch_city`, `open_date`, `currency`, `status` | **`balance` does NOT exist** on `public.accounts`; `0003` & `PostgresReadOnlyToolSource` omit `balance`. | `admin`, `risk_analyst`, `business_analyst` | **BLOCKED ON RLS & ROLES** *(also requires updating FINN `balance` contract if metadata-only accounts are used)* |
| **FINN / SHERLOCK** | `get_transaction_history` (`gw_get_transaction_history(TEXT)`) | `public.transactions` | `transaction_id`, `customer_id`, `account_id`, `merchant_id`, `amount_inr` (→ `amount`), `txn_type`, `category`, `txn_datetime` (→ `timestamp`), `status`, `is_international`, `is_flagged` | No `currency` or `created_at` column (`'INR'::text` & `txn_datetime` used). | `admin`, `risk_analyst`, `business_analyst` (FINN); `admin`, `risk_analyst` (SHERLOCK) | **BLOCKED ON RLS & ROLES** |
| **SHERLOCK** | `get_fraud_alerts` (`gw_get_fraud_alerts(TEXT)`) | `public.fraud_alerts` | `alert_id`, `customer_id`, `transaction_id`, `fraud_type`, `rule_triggered`, `alert_status`, `loss_amount_inr`, `alert_date` | `severity`, `indicator_type`, `status`, `created_at` do NOT exist; `0003` updated to actual columns. | `admin`, `risk_analyst` (**Business Analyst DENIED**) | **BLOCKED ON RLS & ROLES** |
| **ATLAS** | `get_merchant_analytics` | *`public.merchant_metrics` missing* | Could be derived from `transactions` JOIN `merchants` (`merchant_id`, `merchant_name`, `category`, `merchant_city`) | Not equivalent to precomputed `merchant_metrics`; blocked on RLS + explicit contract approval. | `admin`, `business_analyst` | **UNSUPPORTED / DISABLED (HTTP 501, no synthetic fallback)** |
| **ATLAS** | `get_customer_segmentation` | *`public.customer_segments` missing* | Could be derived from `customers.segment` (+ `transactions` for `avg_spend`) | Not equivalent to precomputed `customer_segments`; blocked on RLS + explicit contract approval. | `admin`, `business_analyst` | **UNSUPPORTED / DISABLED (HTTP 501, no synthetic fallback)** |

---

## 2. Financial Write & Synthetic Fallback Rules

- All financial write operations (`INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`) remain **disabled**.
- `PostgresReadOnlyToolSource` executes `SET TRANSACTION READ ONLY` before every gateway query.
- Unsupported live tools raise `UnsupportedLiveAnalyticsError` (`501`) and **never** fall back to synthetic fixtures.
