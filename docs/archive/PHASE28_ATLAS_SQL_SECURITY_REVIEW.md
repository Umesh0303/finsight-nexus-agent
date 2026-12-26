# Phase 28 â€” ATLAS SQL Security and Migration Review (`0005`)

**Target File:** `migrations/0005_phase18_2_atlas_and_public_rls.sql`  
**Date:** 2026-12-24  
**Mode:** Strictly READ-ONLY security review (no SQL executed, no files modified).

---

## 1. Final Recommendation

**Verdict: `APPROVED WITH CHANGES`**

The two `SECURITY DEFINER` ATLAS aggregate functions (`agent_system.gw_get_merchant_analytics` and `agent_system.gw_get_customer_segments`) are **well-hardened** (locked `search_path = ''`, strict input validation, server-derived actor/role checks, zero dynamic SQL, k-anonymity `>= 5`, 7-day minimum date window, 30/hr atomic budget, and PII-free md5 audit logging).

However, **3 targeted SQL corrections** are recommended before applying `0005` to live Supabase (see Section 6).

---

## 2. Migration Compatibility & Dependency Findings

- **Runtime Dependencies:** `0005` depends on `0001` (`agent_system` schema) and `0002` (`nexus_api_role`, `nexus_worker_role`, `current_actor_user_id()`, `current_actor_role()`), both of which are **already applied** in Supabase.
- **No Forward Dependencies:** `0005` does not assume any objects from `0006`, `0007`, or `0008`.
- **Applied Status:** `0005` has **not** been applied to live Supabase.
- **Stated Dependency Warning (`PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`):**
  - `0005` header lists `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` as a dependency. That script revokes `PUBLIC`/`anon` `SELECT` and `PUBLIC`/`anon`/`authenticated` DML on `public.customers`, `accounts`, `transactions`, `fraud_alerts`, and `merchants`.
  - **Impact:** If the FinSight frontend still relies on `authenticated` or `anon` PostgREST access to any of those 5 tables, running `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` without verifying frontend usage will break those queries. `0005` itself does **not** alter `anon` or `authenticated` grants on `public.*`.
- **Schema Column Check Required Before Execution:**
  - `gw_get_merchant_analytics` references `public.merchants(merchant_id, merchant_name, category, merchant_city)` and `public.transactions(transaction_id, merchant_id, amount_inr, txn_datetime)`.
  - `gw_get_customer_segments` references `public.customers(customer_id, segment)` and `public.transactions(customer_id, amount_inr, txn_datetime)`.
  - Confirm `public.merchants.merchant_city` and `public.customers.segment` exist in live Supabase before executing `0005`.

---

## 3. Function-by-Function Security Review

### A. `agent_system.gw_get_merchant_analytics(...)` (`0005:66-149`)
- **Search Path & Owner:** `SECURITY DEFINER`, `VOLATILE`, `SET search_path = ''`; owned by executing role (`postgres` in Supabase SQL Editor).
- **Actor & Role Validation:** Rejects `v_actor_id IS NULL` or `v_actor_role NOT IN ('admin', 'business_analyst')` with `ERRCODE = '42501'`.
- **Input Validation:** Validates `p_category` (`1..64`), `p_merchant_city` (`1..64`), `p_start_date <= p_end_date`, `p_limit` (`1..200`). Zero dynamic SQL.
- **Budget & Audit:** Atomic `INSERT ... ON CONFLICT DO UPDATE` on `agent_system.atlas_query_budgets` (`> 30/hr` raises `54000`); logs `md5` query fingerprint to `agent_system.atlas_query_audit` with zero PII.

### B. `agent_system.gw_get_customer_segments(...)` (`0005:151-229`)
- **Search Path & Owner:** `SECURITY DEFINER`, `VOLATILE`, `SET search_path = ''`; owned by `postgres`.
- **Actor & Role Validation:** Rejects `v_actor_id IS NULL` or `v_actor_role NOT IN ('admin', 'business_analyst')` with `ERRCODE = '42501'`.
- **Data Protection & k-Anonymity:**
  - Enforces `p_min_cohort_size BETWEEN 5 AND 1000`.
  - Enforces `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size`.
  - Enforces `(p_end_date - p_start_date) >= 6` (minimum 7-day window when date bounds are supplied, mitigating differencing attacks).
- **Budget & Audit:** Same 30/hr budget and `md5` audit logging.

---

## 4. Existing vs. Proposed Permissions

| Role | `agent_system.gw_get_*` | `agent_system.atlas_query_*` | `public.merchants` | `public.customers/accounts/transactions/fraud_alerts` |
| :--- | :--- | :--- | :--- | :--- |
| `nexus_api_role` (`nexus_api_login`) | `EXECUTE` (proposed in `0005`) | None directly (accessed via `SECURITY DEFINER`) | RLS policy `p_nexus_merchants_select` (`admin`, `business_analyst`), **missing `GRANT SELECT`** | RLS policy `p_nexus_*_admin_select` (`admin` only), **missing `GRANT SELECT`** |
| `nexus_worker_role` (`nexus_worker_login`) | `EXECUTE` (proposed in `0005`) | None directly | Same as `nexus_api_role` | Same as `nexus_api_role` |
| `authenticated` | Revoked (`PUBLIC` revoked) | Revoked (`PUBLIC` revoked; add explicit `anon`/`authenticated` revoke) | Unchanged by `0005` | Unchanged by `0005` |
| `anon` | Revoked (`PUBLIC` revoked) | Revoked (`PUBLIC` revoked; add explicit `anon`/`authenticated` revoke) | Unchanged by `0005` | Unchanged by `0005` |
| `PUBLIC` | Revoked (`0005:231-232`) | Revoked (`0005:49,62`) | Unchanged by `0005` | Unchanged by `0005` |

---

## 5. Risks and Severity

1. **[Medium] Missing `GRANT SELECT` on `public.*` for `nexus_api_role` / `nexus_worker_role`:** `0005` creates RLS policies (`p_nexus_*_select`) on the 5 `public` tables, but does not grant `SELECT` on those tables to `nexus_api_role`/`nexus_worker_role`. (Does not block `gw_get_*` because they are `SECURITY DEFINER`, but blocks direct RLS-scoped `SELECT` queries by `FINN`/`SHERLOCK`.)
2. **[Medium] Missing explicit `anon`/`authenticated` revokes & `SELECT` audit policy on `atlas_query_budgets`/`atlas_query_audit`:** Both tables have `FORCE ROW LEVEL SECURITY` with zero policies and only `REVOKE ALL ... FROM PUBLIC` (missing explicit `anon`/`authenticated` revokes like `0002`/`0007`).
3. **[Low] `VOLATILE` function requirement:** `gw_get_*` write to budget/audit tables, so callers must invoke them inside a standard `unit_of_work`, not `READ ONLY` transactions.

---

## 6. Exact SQL Corrections Recommended Before Approval

1. **Add explicit `anon`/`authenticated` revokes & admin-only read policy on `atlas_query_audit`:**
   ```sql
   DO $$
   BEGIN
       IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
           EXECUTE 'REVOKE ALL ON TABLE agent_system.atlas_query_budgets FROM anon';
           EXECUTE 'REVOKE ALL ON TABLE agent_system.atlas_query_audit FROM anon';
       END IF;
       IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
           EXECUTE 'REVOKE ALL ON TABLE agent_system.atlas_query_budgets FROM authenticated';
           EXECUTE 'REVOKE ALL ON TABLE agent_system.atlas_query_audit FROM authenticated';
       END IF;
   END
   $$;

   DROP POLICY IF EXISTS p_atlas_query_audit_admin_select ON agent_system.atlas_query_audit;
   CREATE POLICY p_atlas_query_audit_admin_select ON agent_system.atlas_query_audit
       FOR SELECT TO nexus_api_role, nexus_worker_role
       USING (agent_system.current_actor_is_worker() OR agent_system.current_actor_role() = 'admin');
   ```
2. **Add narrow `SELECT` grants on `public.*` for `nexus_api_role, nexus_worker_role` (if `0005` is also meant to enable `p_nexus_*_select`):**
   ```sql
   GRANT SELECT ON public.merchants TO nexus_api_role, nexus_worker_role;
   -- Only if FINN/SHERLOCK live admin queries are also enabled:
   GRANT SELECT ON public.customers, public.accounts, public.transactions, public.fraud_alerts
       TO nexus_api_role, nexus_worker_role;
   ```
3. **Verify `public.merchants.merchant_city` and `public.customers.segment` columns exist** in Supabase before executing `0005`.
