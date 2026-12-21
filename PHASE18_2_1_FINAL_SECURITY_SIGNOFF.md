# PHASE 18.2.1 — Final SQL Security Sign-Off Audit

**Audit Mode:** Strictly Read-Only (No application, SQL, or test files modified; no remote Supabase connection, deployment, commit, or push)  
**Overall Sign-Off Verdict:** **NO-GO FOR REMOTE SUPABASE** (Local SQL drafts are partially ready; runtime API/worker DSN separation is **FAIL**, and `PHASE16_RLS_MIGRATION_DRAFT.sql` contains an active `customer` `SELECT` policy discrepancy)

---

## Executive Summary of Section Verdicts

| Section | Area | Verdict | Key Finding |
|---|---|---|---|
| 1 | Financial ACL Verification | **PASS** | Table & column DML/REFERENCES/TRIGGER revoked from `PUBLIC`/`anon`/`authenticated`; `SELECT` granted to `nexus_api_role, nexus_worker_role`; `profiles` & `rag_documents` preserved. |
| 2 | API/Worker Identity Verification | **FAIL** | SQL roles (`nexus_api_login`, `nexus_worker_login`) exist in `0002`, but Python runtime (`Settings`, `PostgresDatabase`, `src/main.py`, `src/worker.py`) still uses a single `settings.database_url` and never enforces login-role separation. |
| 3 | ATLAS SQL Security Review | **PARTIAL** | `SECURITY DEFINER`, `search_path = ''`, role check (`42501`), k-anonymity (`>= 5`), limits (`1..200`), and date validation are present; however, repeated/overlapping date-window inference is not blocked, and `nexus.actor_role` GUC is caller-settable within a DB session. |
| 4 | RLS Policy Verification | **PARTIAL** | `0005` `p_nexus_*` policies enforce the Phase 18.2 matrix for `nexus_api_role`/`nexus_worker_role`, **but** `PHASE16_RLS_MIGRATION_DRAFT.sql` (L275–400) still grants `authenticated` `customer` `SELECT` on `customers`, `accounts`, `transactions`, and `merchants`. |
| 5 | Existing Public Objects | **PARTIAL** | No `CASCADE` and no `DROP` of `public` tables/triggers; rollback dependency order verified in PG 18.6. Only 1 synthetic `rag_documents` trigger was tested locally; all 13 audited production triggers and `profiles` policies were not tested in PG 18.6. |
| 6 | Test Coverage | **PARTIAL** | 1 comprehensive PG 18.6 test passed (`1 passed in 12.01s`), but idempotency, `SET ROLE` cross-role denial, `anon`/`authenticated` `SET LOCAL ROLE` table checks, `admin` ATLAS calls, and 12 of 13 production triggers remain untested. |

---

## 1. Financial ACL Verification — **PASS**

### Inspected Files
- `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` (L22–38)
- `migrations/0003_milestone3_readonly_data_gateway.sql` (L115–119)
- `migrations/0004_phase18_2_public_function_hardening.sql` (L8–50)

### Privilege Matrix (Post-ACL Reconciliation + `0003` + `0004`)

| Object | `PUBLIC` | `anon` | `authenticated` | `nexus_api_role` / `nexus_worker_role` |
|---|---|---|---|---|
| `public.customers` | None | None | `SELECT` only (gated by RLS) | `SELECT` only (gated by RLS) |
| `public.accounts` | None | None | `SELECT` only (gated by RLS) | `SELECT` only (gated by RLS) |
| `public.transactions` | None | None | `SELECT` only (gated by RLS) | `SELECT` only (gated by RLS) |
| `public.fraud_alerts` | None | None | `SELECT` only (gated by RLS) | `SELECT` only (gated by RLS) |
| `public.merchants` | None | None | `SELECT` only (gated by RLS) | `SELECT` only (gated by RLS) |
| `public.profiles` | Unchanged | Unchanged | Unchanged | No direct table grant (`read_user_profile_status` `SECURITY DEFINER` only) |
| `public.rag_documents` | Unchanged | Unchanged | Unchanged | None |
| `public.handle_rag_document_updated_at()` | Revoked | Revoked | Revoked (trigger still fires) | None |
| `public.normalize_canonical_customer_id(text)` | Revoked | Revoked | `EXECUTE` preserved | None |
| `public.current_authenticated_customer_id()` | Revoked | Revoked | `EXECUTE` preserved | None |

- Table-level `REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER` on the 5 financial tables (`PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql:22-32`) also removes column-level `INSERT`, `UPDATE`, and `REFERENCES` grants in PostgreSQL.

---

## 2. API/Worker Identity Verification — **FAIL**

### Evidence
- **SQL (`migrations/0002_milestone2_runtime_roles_and_rls.sql:11-26`):**
  - `nexus_api_login` (`LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT`, `rolbypassrls = false`) is granted `nexus_api_role` only.
  - `nexus_worker_login` (`LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT`, `rolbypassrls = false`) is granted `nexus_worker_role` only.
- **Python Runtime Wiring (Missing):**
  - `src/config/settings.py:61` defines only a single `database_url: SecretStr` (no `api_database_url` / `worker_database_url`).
  - `src/data_access/db.py:51` (`PostgresDatabase.__init__`) unconditionally reads `settings.database_url.get_secret_value()` for both `role="api"` and `role="worker"`.
  - `src/data_access/db.py:111-120` (`verify_non_privileged_runtime_role`) only rejects `postgres` and `supabase_admin`; it does not verify that `role="api"` connected as `nexus_api_login` or `role="worker"` connected as `nexus_worker_login`, and `src/main.py:36-46` never calls `verify_non_privileged_runtime_role()` at startup.
  - `src/worker.py:224-231` uses the same `settings.database_url` and calls `PostgresDatabase(settings, role="worker")`.
- **Transaction-Pooling Safety (Passed at UoW level):**
  - `src/data_access/db.py:165-204` (`PostgresUnitOfWork.set_actor_context`) sets `nexus.*` and `request.jwt.*` GUCs using `set_config(..., true)` (`is_local=true`), preventing cross-request context leakage on Supavisor transaction pooling.

**Reason for FAIL:** Runtime configuration and startup validation do not yet wire or enforce separate `nexus_api_login` and `nexus_worker_login` DSNs.

---

## 3. ATLAS SQL Security Review — **PARTIAL**

### Inspected Definitions
- `migrations/0005_phase18_2_atlas_and_public_rls.sql:39-89` (`agent_system.gw_get_merchant_analytics`)
- `migrations/0005_phase18_2_atlas_and_public_rls.sql:91-135` (`agent_system.gw_get_customer_segments`)

### Findings
- **Verified Controls:**
  - Both functions use `SECURITY DEFINER`, `STABLE`, `SET search_path = ''`, `REVOKE ALL ... FROM PUBLIC`, and `GRANT EXECUTE ... TO nexus_api_role, nexus_worker_role`.
  - Both check `agent_system.current_actor_role() NOT IN ('admin', 'business_analyst')` and raise `42501`.
  - `gw_get_merchant_analytics` validates `p_start_date <= p_end_date` and `p_limit BETWEEN 1 AND 200`, returning non-PII `(merchant_id, merchant_name, category, total_volume, tx_count)`.
  - `gw_get_customer_segments` validates `p_start_date <= p_end_date` and `p_min_cohort_size BETWEEN 5 AND 1000`, enforces `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size`, and returns non-PII `(segment_name, customer_count, avg_spend)`.
- **Security Gaps:**
  1. **Repeated-query / overlapping-window inference:** Narrow or shifting date ranges (`p_start_date`, `p_end_date`) can be issued repeatedly to infer spend deltas for cohorts at or near size 5.
  2. **Session-trust boundary:** Because `gw_get_*` are `SECURITY DEFINER` and authorize via `current_setting('nexus.actor_role', true)`, any SQL session authenticated as `nexus_api_login` or `nexus_worker_login` could elevate if SQL injection or arbitrary SQL execution existed (mitigated only by parameterized `psycopg` queries).

---

## 4. RLS Policy Verification — **PARTIAL**

| Role | `customers` | `accounts` | `transactions` | `fraud_alerts` | `merchants` |
|---|---|---|---|---|---|
| `ADMIN` (`nexus_api_role` / `0005`) | Read-only (`p_nexus_customers_admin_select`) | Read-only (`p_nexus_accounts_admin_select`) | Read-only (`p_nexus_transactions_admin_select`) | Read-only (`p_nexus_fraud_alerts_admin_select`) | Read-only (`p_nexus_merchants_select`) |
| `BUSINESS_ANALYST` (`nexus_api_role` / `0005`) | Denied | Denied | Denied | Denied | Read-only (`p_nexus_merchants_select`) |
| `RISK_ANALYST` (`nexus_api_role` / `0005`) | Denied | Denied | Denied | Denied | Denied |
| `CUSTOMER` (`nexus_api_role` / `0005`) | Denied | Denied | Denied | Denied | Denied |
| `UNASSIGNED` (`nexus_api_role` / `0005`) | Denied | Denied | Denied | Denied | Denied |
| `CUSTOMER` (`authenticated` / `PHASE16_RLS_MIGRATION_DRAFT.sql`) | **ALLOWED (Own row, L275-289)** | **ALLOWED (Own row, L308-322)** | **ALLOWED (Own row, L341-355)** | Denied | **ALLOWED (L377-397)** |
| `ANONYMOUS` (`anon`) | Denied (no grant, no policy) | Denied | Denied | Denied | Denied |

**Reason for PARTIAL:** While `0005` enforces the exact Phase 18.2 matrix for NEXUS runtime roles, `PHASE16_RLS_MIGRATION_DRAFT.sql` (L275–400) still creates `p_customers_own_select`, `p_accounts_own_select`, `p_transactions_own_select`, and `p_merchants_active_roles_select` granting `customer` `SELECT` access via PostgREST `authenticated`. That draft must be reconciled before remote execution if customer self-service is to remain disabled.

---

## 5. Existing Public Objects & Rollbacks — **PARTIAL**

- **Preserved:** No `CASCADE` is used in any migration or rollback script (`scripts/db/rollback_phase18_2_public_policies.sql`, `scripts/db/rollback_agent_system.sql`, `scripts/db/rollback_nexus_roles.sql`, `PHASE16_RLS_ROLLBACK_DRAFT.sql`). No existing `public` tables, triggers, or `profiles` policies are dropped.
- **Verified in PG 18.6:** Rollback dependency order (`rollback_phase18_2_public_policies.sql` -> `rollback_agent_system.sql` -> `rollback_nexus_roles.sql` -> `PHASE16_RLS_ROLLBACK_DRAFT.sql`) and `trg_rag_documents_updated_at` firing after `0004`.
- **Gap:** Only 1 synthetic trigger (`trg_rag_documents_updated_at`) was tested; the remaining 12 audited production triggers and all 4 `public.profiles` policies were not reproduced or exercised in PG 18.6.

---

## 6. Test Coverage Analysis — **PARTIAL**

- **Tested in `tests/phase18/test_phase18_2_postgres_security.py` (`1 passed in 12.01s`):**
  - ACL reconciliation (`table_privileges` & `column_privileges` empty for DML/REFERENCES/TRIGGER on `anon`, `authenticated`, `PUBLIC`).
  - Forward sequence: `PHASE16_RLS_MIGRATION_DRAFT.sql` -> `0001` -> `0002` -> `0003` -> `0004` -> `0005`.
  - `nexus_api_login` & `nexus_worker_login` `rolcanlogin`/`rolsuper`/`rolbypassrls`/membership.
  - `0004` `EXECUTE` privileges and `rag_documents` update trigger.
  - `0002` `agent_tasks` RLS (`risk_analyst` denied `INSERT`; `business_analyst` insert/read; `nexus_worker_login` read).
  - `0005` 5-table matrix via `nexus_api_login` (`admin`, `business_analyst`, `risk_analyst`, `customer`, `unassigned`).
  - `gw_get_merchant_analytics` & `gw_get_customer_segments` for `business_analyst`, k-anonymity suppression (`vip` size 2 suppressed, `retail` size 6 returned), boundary exceptions (`min_cohort_size` 4 & 1001, `limit` 201, inverted dates), and `InsufficientPrivilege` for `risk_analyst`/`customer`/`unassigned`.
  - Clean rollback preserving `public.profiles` and `public.rag_documents`.
- **Untested Scenarios:**
  1. Migration re-execution / idempotency (`0001`–`0005` run twice).
  2. Cross-role `SET ROLE` denial (`nexus_api_login` trying `SET ROLE nexus_worker_role` and vice versa).
  3. Direct `SET LOCAL ROLE anon` and `SET LOCAL ROLE authenticated` (`auth.uid()`) queries against the 5 financial tables.
  4. `gw_get_merchant_analytics` / `gw_get_customer_segments` with `admin` role, `category`/`merchant_city`/`p_segment_name`/date filters, and `limit = 0`, `1`, `200`.
  5. `agent_system` RLS denial for `risk_analyst` on `approval_requests`, `approval_decisions`, `action_executions`, `verification_records`, and `audit_logs`.
  6. All 13 production Supabase triggers and all 4 `public.profiles` policies.

---

## 7. Remaining Risks & Required Actions Before Remote Approval

1. **Wire separate API & worker DSNs in Python** (`Settings`, `PostgresDatabase`, `src/main.py`, `src/worker.py`) and verify `current_user` at startup (`nexus_api_login` vs `nexus_worker_login`).
2. **Reconcile `PHASE16_RLS_MIGRATION_DRAFT.sql`** to remove or disable `customer` `SELECT` policies (`p_customers_own_select`, `p_accounts_own_select`, `p_transactions_own_select`, and `customer` in `p_merchants_active_roles_select`) while customer self-service remains disabled.
3. **Add SQL/test coverage** for migration idempotency, cross-role `SET ROLE` denial, `anon`/`authenticated` `SET LOCAL ROLE` checks, and `admin` ATLAS calls.
4. **Keep remote Supabase execution `NO-GO`** until items 1–3 are resolved and the owner explicitly authorizes execution.
