# Phase 18.2 — SQL Security Review

**Status:** Local Drafts Complete & Verified in Disposable PostgreSQL 18.6  
**Remote Supabase Execution:** **NO-GO** (Pending explicit owner review and authorization)

---

## 1. Summary of SQL Changes

| File | Scope | Change Summary |
|---|---|---|
| `migrations/0002_milestone2_runtime_roles_and_rls.sql` | `agent_system` roles & RLS | Removed `'risk_analyst'` from all `agent_system` RLS policies (`p_agent_tasks_select`, `p_agent_tasks_insert`, `p_agent_tasks_update`, `p_action_proposals_all`, `p_approval_requests_all`, `p_audit_logs_select`); added separate `nexus_api_login` and `nexus_worker_login` roles. |
| `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` | `public` financial ACLs | Revokes table- and column-level DML, `REFERENCES`, `TRIGGER`, and `anon`/`PUBLIC` `SELECT` on `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants` while preserving `profiles`, `rag_documents`, and all existing triggers. |
| `migrations/0003_milestone3_readonly_data_gateway.sql` | `agent_system` raw gateway | Preserves `SECURITY INVOKER` `admin`-only functions (`gw_get_account_balances`, `gw_get_transaction_history`, `gw_get_fraud_alerts`) and grants `SELECT` on the 5 `public` financial tables to `nexus_api_role, nexus_worker_role` (gated by RLS). |
| `migrations/0004_phase18_2_public_function_hardening.sql` | `public` function ACLs | Revokes `PUBLIC` and `anon` `EXECUTE` on `handle_rag_document_updated_at()`, `normalize_canonical_customer_id(text)`, and `current_authenticated_customer_id()`; preserves `authenticated` `EXECUTE` on the two RLS helpers and preserves `rag_documents` trigger execution. |
| `migrations/0005_phase18_2_atlas_and_public_rls.sql` | `public` RLS + ATLAS gateway | Adds `p_nexus_*` `SELECT` policies on the 5 `public` tables (`admin` all 5; `business_analyst` `merchants` only) and implements `gw_get_merchant_analytics` and `gw_get_customer_segments` aligned with `src/agents/atlas/contracts.py`. |
| `scripts/db/rollback_phase18_2_public_policies.sql` | Rollback (`public` NEXUS ACL/RLS) | Drops `p_nexus_*` policies and revokes `SELECT` from `nexus_api_role` / `nexus_worker_role` on the 5 `public` tables without `CASCADE`. |
| `scripts/db/rollback_agent_system.sql` | Rollback (`agent_system`) | Updated dependency order (drops tables before helper functions and drops `gw_get_*` functions) without `CASCADE`, staying strictly scoped to `agent_system`. |
| `scripts/db/rollback_nexus_roles.sql` | Rollback (roles) | Drops `nexus_worker_login`, `nexus_api_login`, `nexus_worker_role`, `nexus_api_role`. |

---

## 2. Detailed Change Analysis

### 2.1 `migrations/0002_milestone2_runtime_roles_and_rls.sql`
- **Original behavior:** `p_agent_tasks_select`, `p_agent_tasks_insert`, `p_agent_tasks_update`, `p_action_proposals_all`, `p_approval_requests_all`, and `p_audit_logs_select` permitted `'risk_analyst'`. Only `NOLOGIN` roles (`nexus_api_role`, `nexus_worker_role`) existed without dedicated login roles.
- **Corrected behavior:** Removed `'risk_analyst'` from all six policies. Created `nexus_api_login` (member of `nexus_api_role` only) and `nexus_worker_login` (member of `nexus_worker_role` only) with `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT` (defaulting to `rolbypassrls = false` without using the `BYPASSRLS` keyword).
- **Security reason:** Aligns database RLS with the Phase 16 authorization matrix (denying `risk_analyst` until a verified row-level assignment mechanism exists) and enforces least-privilege separation between API and worker database connections.
- **Expected impact:** `risk_analyst` cannot insert or read `agent_system` task/proposal/approval/audit rows. API and worker processes must use distinct DSNs (`nexus_api_login` vs `nexus_worker_login`).
- **Rollback approach:** `scripts/db/rollback_agent_system.sql` followed by `scripts/db/rollback_nexus_roles.sql`.
- **Test evidence:** `test_phase18_2_migrations_and_rollback` verified `rolcanlogin = true`, `rolsuper = false`, `rolbypassrls = false`, single-role membership, `risk_analyst` `INSERT` denial (`InsufficientPrivilege`), `business_analyst` task insert/select, and `nexus_worker_login` task read.

### 2.2 `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`
- **Original behavior:** `anon` and `authenticated` held broad `INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, SELECT` privileges on `public.customers`, `accounts`, `transactions`, `fraud_alerts`, and `merchants` (confirmed by Queries 1–2).
- **Corrected behavior:** Revokes `INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER` from `PUBLIC, anon, authenticated` and `SELECT` from `PUBLIC, anon` on all five tables, without touching `public.profiles`, `public.rag_documents`, or any existing triggers.
- **Security reason:** Eliminates unauthorized write and anonymous read exposure before enabling NEXUS runtime policies.
- **Expected impact:** `anon` and `authenticated` lose all table- and column-level DML/REFERENCES/TRIGGER privileges on the five financial tables.
- **Rollback approach:** Pre-migration ACLs are not automatically restored by NEXUS rollback; owner backup of `pg_default_acl` / grants is required if restoration is ever desired.
- **Test evidence:** Verified `information_schema.table_privileges` and `information_schema.column_privileges` return 0 rows for `INSERT/UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER` on `anon`, `authenticated`, and `PUBLIC`.

### 2.3 `migrations/0003_milestone3_readonly_data_gateway.sql` & `migrations/0005_phase18_2_atlas_and_public_rls.sql`
- **Original behavior:** `0003` contained only the three `SECURITY INVOKER` `admin`-only raw functions without `public` table `SELECT` grants/policies for NEXUS roles or ATLAS aggregate functions.
- **Corrected behavior:**
  - `0003` retains the three `SECURITY INVOKER` `admin`-only raw functions and grants `SELECT` on the five `public` tables to `nexus_api_role, nexus_worker_role`.
  - `0005` adds `p_nexus_*` `SELECT` RLS policies (`admin` on all 5; `business_analyst` on `merchants` only; `risk_analyst`, `customer`, `unassigned`, `anon` denied) and creates `agent_system.gw_get_merchant_analytics` and `agent_system.gw_get_customer_segments`.
- **Security reason:** Keeping `gw_get_merchant_analytics` and `gw_get_customer_segments` in `0005` preserves `0003` as strictly `SECURITY INVOKER` while allowing `business_analyst` to query k-anonymized / non-PII aggregates (`SECURITY DEFINER` with `SET search_path = ''`, explicit role check raising `42501`, date/limit/k-anonymity validation) without granting raw `SELECT` on `public.customers` or `public.transactions`.
- **ATLAS contract comparison (`src/agents/atlas/contracts.py`):**
  - `gw_get_merchant_analytics` returns `(merchant_id, merchant_name, category, total_volume, tx_count)` matching `MerchantMetricRow`, reading `public.merchants.merchant_city` and `public.transactions.amount_inr` / `txn_datetime`.
  - `gw_get_customer_segments` returns `(segment_name, customer_count, avg_spend)` matching `CustomerSegmentRow`, enforcing `min_cohort_size` between `5` and `1000` via `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size` and returning zero PII.
- **Rollback approach:** `scripts/db/rollback_phase18_2_public_policies.sql` + `scripts/db/rollback_agent_system.sql`.
- **Test evidence:** Verified `admin` read-only on all 5 tables, `business_analyst` `merchants`-only, denials for `risk_analyst`/`customer`/`unassigned`, ATLAS aggregate outputs, k-anonymity suppression (`vip` cohort size 2 suppressed; `retail` cohort size 6 returned), and rejection of `min_cohort_size` `< 5` or `> 1000`, `limit > 200`, and `start_date > end_date`.

### 2.4 `migrations/0004_phase18_2_public_function_hardening.sql`
- **Original behavior:** `PUBLIC` and `anon` held `EXECUTE` on `public.handle_rag_document_updated_at()`, `public.normalize_canonical_customer_id(text)`, and `public.current_authenticated_customer_id()`.
- **Corrected behavior:** Revokes `EXECUTE` from `PUBLIC` and `anon` on all three functions while keeping `EXECUTE` for `authenticated` on `normalize_canonical_customer_id(text)` and `current_authenticated_customer_id()`.
- **Security reason:** Prevents anonymous RPC invocation of internal trigger/helper functions while preserving RLS policy evaluation and `rag_documents` `BEFORE UPDATE` trigger execution.
- **Rollback approach:** Grant `EXECUTE` back to `PUBLIC`/`anon` if ever required (not recommended).
- **Test evidence:** Verified `has_function_privilege('anon', ..., 'EXECUTE')` is `false` for all three, `has_function_privilege('authenticated', ..., 'EXECUTE')` is `true` for the two RLS helpers, and `UPDATE public.rag_documents` as `authenticated` advances `updated_at`.

---

## 3. Unresolved Risks

1. **Runtime DSN separation (`src/data_access/db.py`):** `PostgresDatabase` currently reads a single `settings.database_url`. Deploying separate `nexus_api_login` and `nexus_worker_login` identities requires configuring distinct `DATABASE_URL` values for the API service and worker service at deployment time.
2. **Customer self-service remains disabled:** `customer` role remains denied on all five financial tables pending a separately reviewed row-level ownership RLS design.
3. **Narrow-window inference on `gw_get_customer_segments`:** `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size` prevents returning cohorts smaller than 5, and `p_min_cohort_size` is bounded to `[5, 1000]`, though overlapping date-range differencing across large cohorts is not rate-limited at the SQL layer.
4. **Remote Supabase execution:** All SQL remains **NO-GO** for remote Supabase until explicit owner review and authorization.
