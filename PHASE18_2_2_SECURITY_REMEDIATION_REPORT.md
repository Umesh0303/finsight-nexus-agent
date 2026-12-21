# PHASE 18.2.2 — Security Gap Remediation Report

**Final Verdict:** **PASS** (All local security gaps from `PHASE18_2_1_FINAL_SECURITY_SIGNOFF.md` remediated and verified locally)  
**Remote Supabase Execution:** **NO-GO** (Pending owner review and explicit authorization; zero remote Supabase, Render, or Git push actions performed)

---

## 1. Modified & Added Files

| File | Purpose |
|---|---|
| `PHASE16_RLS_MIGRATION_DRAFT.sql` | Removed `p_customers_own_select`, `p_accounts_own_select`, `p_transactions_own_select`, and `'customer'` from `p_merchants_active_roles_select` (plus Preflight 2 checks); `customer` is now denied all 5 financial tables. |
| `PHASE16_RLS_ROLLBACK_DRAFT.sql` | Updated to drop the 5 remaining Phase 18.2.2 `authenticated` policies without `CASCADE`. |
| `migrations/0005_phase18_2_atlas_and_public_rls.sql` | Added `agent_system.current_actor_user_id() IS NULL` denial, parameter length checks (`1..64`), and 7-day minimum date window (`(p_end_date - p_start_date) < 6`) on `gw_get_customer_segments`. |
| `src/config/settings.py` | Added `worker_database_url: SecretStr`; staging/production worker mode now fails closed if `worker_database_url` is missing or identical to `database_url`. |
| `src/data_access/db.py` | Wired `PostgresDatabase(..., role="worker")` to `worker_database_url`; enhanced `verify_non_privileged_runtime_role()` to reject superuser, `rolbypassrls`, and cross-role API/worker connections. |
| `src/main.py` | Added startup call to `db.verify_non_privileged_runtime_role()` in FastAPI `lifespan`. |
| `tests/phase16/test_phase16_rls_and_agent_contracts.py` | Updated Phase 16 SQL contract assertions to verify `customer` denial. |
| `tests/phase16/test_live_postgres_rls.py` | Updated PG 18.6 test to verify `customer` denial across all 5 tables and `p_customers_admin_select` preflight. |
| `tests/phase18/test_phase18_2_postgres_security.py` | Updated ATLAS calls to supply `nexus.actor_user_id`. |
| `tests/phase18/test_phase18_2_2_remediation.py` | Added offline + PG 18.6 tests for `worker_database_url`, customer denial, cross-role `SET ROLE` denial, Python `verify_non_privileged_runtime_role()`, ATLAS actor/window checks, and RAG/profile/login-history triggers. |

---

## 2. Actor Authentication & API/Worker Identity Design

- **API Identity:** FastAPI verifies the Supabase JWT (`sub`) and resolves `IdentityContext` from `public.profiles`. `PostgresDatabase(settings, role="api")` connects using `settings.database_url` (`nexus_api_login`) and verifies at startup (`src/main.py` lifespan) that the connection is non-superuser, `NOBYPASSRLS`, and not a member of `nexus_worker_role`.
- **Worker Identity:** `NexusBackgroundWorker` connects using `settings.worker_database_url` (`nexus_worker_login`), verifies at startup (`src/worker.py`) that it is not a member of `nexus_api_role`, and re-resolves `public.profiles` before executing any task.
- **Database Trust Boundary:** `PostgresUnitOfWork.set_actor_context` propagates `nexus.actor_user_id`, `nexus.actor_role`, `nexus.actor_scope`, `nexus.is_worker`, and `request.jwt.*` using `set_config(..., true)` (`is_local=true` for Supavisor transaction pooling). `gw_get_*` functions in `0005` now reject missing `nexus.actor_user_id` (`IS NULL`) in addition to unauthorized roles. Because `nexus_api_login` and `nexus_worker_login` are backend-only credentials never exposed to clients, arbitrary clients cannot set `nexus.*` GUCs.

---

## 3. Final Financial Privilege & RLS Matrices

### Table/Function Privilege Matrix
- `PUBLIC` / `anon`: **No privileges** on `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants` (`PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`).
- `authenticated`: `SELECT` only (gated by `PHASE16_RLS_MIGRATION_DRAFT.sql`), zero DML/`REFERENCES`/`TRIGGER`.
- `nexus_api_role` / `nexus_worker_role`: `SELECT` only (gated by `0005` RLS) + `EXECUTE` on `gw_get_*` functions.
- `public.profiles` & `public.rag_documents`: Existing protections preserved (`0004` revokes `PUBLIC`/`anon` `EXECUTE` on the 3 helper/trigger functions while preserving `authenticated` RLS helpers and `rag_documents` trigger firing).

### Effective RLS Matrix (`authenticated` & `nexus_api_role`)

| Role | `customers` | `accounts` | `transactions` | `fraud_alerts` | `merchants` |
|---|---|---|---|---|---|
| `admin` | Read-only | Read-only | Read-only | Read-only | Read-only |
| `business_analyst` | Denied | Denied | Denied | Denied | Read-only |
| `risk_analyst` | Denied | Denied | Denied | Denied | Denied |
| `customer` | Denied | Denied | Denied | Denied | Denied |
| `unassigned` | Denied | Denied | Denied | Denied | Denied |
| `anon` | Denied | Denied | Denied | Denied | Denied |

---

## 4. ATLAS Security Findings

- `gw_get_merchant_analytics` & `gw_get_customer_segments` (`0005`): `SECURITY DEFINER`, `STABLE`, `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO nexus_api_role, nexus_worker_role`.
- Both require `current_actor_user_id() IS NOT NULL` AND `current_actor_role() IN ('admin', 'business_analyst')`.
- `gw_get_customer_segments` enforces `min_cohort_size` in `[5, 1000]` via `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size` and requires a minimum 7-day window (`(p_end_date - p_start_date) >= 6`) when both dates are supplied.
- **Limitation:** K-anonymity (`>= 5`) and a 7-day minimum window reduce, but do **not** eliminate, repeated-query / overlapping-window inference across large cohorts; full prevention requires audit-backed query budgets or differential privacy.

---

## 5. Remaining Risks

1. **Production `DATABASE_URL` / `WORKER_DATABASE_URL` provisioning:** Separate `nexus_api_login` and `nexus_worker_login` DSNs must be provisioned in Render before enabling `PERSISTENCE_BACKEND=postgres` + `TASK_EXECUTION_MODE=worker`.
2. **Customer self-service:** Intentionally disabled until a separately audited ownership/RLS design is approved.
3. **Production trigger parity:** Disposable PG 18.6 fixtures locally reproduced `rag_documents`, `rag_audit`, `profiles`, and `login_history` protections; live Supabase still has 13 audited triggers that must be verified post-execution in a staging window only after owner approval.
