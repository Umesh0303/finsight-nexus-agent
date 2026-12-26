# Phase 28.1 â€” ATLAS SQL Security Remediation Design

**Date:** 2026-12-24  
**Scope:** Remediation plan for `migrations/0005_phase18_2_atlas_and_public_rls.sql` (strictly read-only design; no SQL executed or files modified).

---

## 1. Final Decision

**`READY FOR SQL PATCH`**

All security mechanics in `0005` are structurally sound. Only a small, surgical SQL patch to `0005` (explicit `anon`/`authenticated` revokes on `atlas_query_*`, `p_atlas_query_audit_admin_select` policy, and separating ATLAS `SECURITY DEFINER` execution from `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`) is needed before owner-approved execution.

---

## 2. Exact Security Issues Identified

1. **Missing explicit `anon` / `authenticated` revokes on `atlas_query_budgets` & `atlas_query_audit`:**
   - `0005:49,62` revokes `PUBLIC` only, whereas `0002` and `0007` explicitly revoke `PUBLIC`, `anon`, and `authenticated` (guarded by `IF EXISTS` on `pg_roles`).
2. **Zero RLS policies on `atlas_query_budgets` & `atlas_query_audit`:**
   - Both have `ENABLE` + `FORCE ROW LEVEL SECURITY` (`0005:47-48,60-61`) with zero `CREATE POLICY` rules (default-deny). While `gw_get_*` (`SECURITY DEFINER` owned by `postgres`) still works, adding an explicit `admin`/`worker` `SELECT` policy on `atlas_query_audit` aligns with `0002`'s `audit_logs` design.
3. **Unnecessary coupling of `0005` `public.*` RLS policies without `GRANT SELECT`:**
   - `0005:7-29` creates `p_nexus_*_select` policies on `public.customers`, `accounts`, `transactions`, `fraud_alerts`, and `merchants`, **without** `GRANT SELECT` to `nexus_api_role`/`nexus_worker_role` (and referencing `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` in the header).
   - For **ATLAS only**, direct `SELECT` grants on `public.customers` and `public.transactions` to `nexus_api_role`/`nexus_worker_role` are **not necessary** because `gw_get_merchant_analytics` and `gw_get_customer_segments` are `SECURITY DEFINER`.

---

## 3. Function Owner & Caller Privilege Matrix

| Principal | Role / Type | `public.merchants`, `customers`, `transactions` | `agent_system.atlas_query_budgets` & `atlas_query_audit` | `agent_system.gw_get_*` |
| :--- | :--- | :--- | :--- | :--- |
| **`postgres`** | Function Owner (`SECURITY DEFINER`) | Owner / `BYPASSRLS` (reads aggregates inside `gw_get_*`) | Owner / `BYPASSRLS` (updates budget & inserts audit inside `gw_get_*`) | Owner |
| **`nexus_api_role`** (`nexus_api_login`) | API Caller | **No `SELECT` needed for ATLAS** | **No direct DML** (`SELECT` on `atlas_query_audit` only if `actor_role='admin'`) | **`EXECUTE` only** |
| **`nexus_worker_role`** (`nexus_worker_login`) | Worker Caller | **No `SELECT` needed for ATLAS** | **No direct DML** (`SELECT` on `atlas_query_audit` if `is_worker`) | **`EXECUTE` only** |
| **`authenticated` / `anon` / `PUBLIC`** | Client Roles | Unchanged by ATLAS `gw_get_*` | **All privileges revoked** | **All privileges revoked** |

### RLS Implications
- Because `postgres` is the function owner (`BYPASSRLS`), `SECURITY DEFINER` **bypasses `FORCE ROW LEVEL SECURITY`** on `public.*` and `agent_system.atlas_query_*`.
- Therefore, tenant/role isolation is enforced **inside the functions**:
  - `v_actor_id IS NULL OR v_actor_role NOT IN ('admin', 'business_analyst')` -> `ERRCODE = '42501'`
  - `SET search_path = ''` (prevents object shadowing)
  - Zero dynamic SQL
  - k-anonymity `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size` (`>= 5`) + minimum 7-day date window (`>= 6` days)
  - 30/hr per-actor query budget (`54000`)

---

## 4. Live Schema Compatibility

- **Locally Verified (`docs/archive/ACTUAL_FINSIGHT_SCHEMA_AUDIT.md`):**
  - `public.merchants`: `merchant_id TEXT`, `merchant_name TEXT`, `category TEXT`, `merchant_city TEXT`.
  - `public.customers`: `customer_id TEXT`, `segment TEXT`, ...
  - `public.transactions`: `transaction_id TEXT`, `customer_id TEXT` (FK -> `customers.customer_id`), `merchant_id TEXT` (FK -> `merchants.merchant_id`), `txn_datetime TIMESTAMPTZ`, `amount_inr NUMERIC`.
- **Unverified Live Supabase Fact:** Live column presence/types in `public.merchants`, `public.customers`, and `public.transactions` must be confirmed via read-only `information_schema.columns` query before executing `0005` in case the live schema changed after Phase 15.

---

## 5. ACL Reconciliation (`0005` vs `0003` vs `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`)

- `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` revokes `PUBLIC`/`anon` `SELECT` and `PUBLIC`/`anon`/`authenticated` DML on all 5 `public.*` financial tables. Do **not** run it until FinSight frontend `authenticated` queries are confirmed unaffected.
- `0003` (`SECURITY INVOKER` functions for `FINN`/`SHERLOCK`) requires `GRANT SELECT` + `p_nexus_*_admin_select` on `public.accounts`, `transactions`, `fraud_alerts`.
- `0005`'s ATLAS functions (`gw_get_merchant_analytics`, `gw_get_customer_segments`) are **self-contained** (`SECURITY DEFINER`) and do **not** conflict with keeping `nexus_api_role`/`nexus_worker_role` without raw `SELECT` on `public.customers` and `public.transactions`.

---

## 6. Exact Proposed SQL Changes (Patch to `0005`)

1. Add explicit `anon` / `authenticated` revokes on `atlas_query_budgets` and `atlas_query_audit` (inside `DO $$ IF EXISTS (SELECT 1 FROM pg_roles ...) $$`), plus `p_atlas_query_audit_admin_select` (`FOR SELECT TO nexus_api_role, nexus_worker_role USING (agent_system.current_actor_is_worker() OR agent_system.current_actor_role() = 'admin')`) and `GRANT SELECT ON TABLE agent_system.atlas_query_audit TO nexus_api_role, nexus_worker_role;`.
2. Add `GRANT SELECT ON public.merchants TO nexus_api_role, nexus_worker_role;` (matching `p_nexus_merchants_select`), and keep `public.customers`/`accounts`/`transactions`/`fraud_alerts` `GRANT SELECT` separate until `FINN`/`SHERLOCK` live reads are explicitly enabled.

---

## 7. Execution Prerequisites & Rollback Considerations

- **Prerequisites:** `0001`, `0002` applied (done), read-only `information_schema.columns` check on `public.merchants.merchant_city` and `public.customers.segment`, and owner approval of the `0005` patch.
- **Rollback:** Create a dedicated non-cascading `rollback_0005_phase18_2_atlas_and_public_rls.sql` dropping `gw_get_merchant_analytics`, `gw_get_customer_segments`, `atlas_query_audit`, `atlas_query_budgets`, and `p_nexus_*_select` policies cleanly.
