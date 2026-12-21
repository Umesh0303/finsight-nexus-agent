# PHASE 18.3.2 — Final Security Validation and Staging Readiness Audit

**Audit Mode:** Strictly Read-Only (Zero edits to source, SQL, migration, test, or rollback files; zero remote Supabase connections or deployments)  
**Overall Staging Readiness Verdict:** **READY FOR STAGING EXECUTION REVIEW (WITH DOCUMENTED CONDITIONS)**  
**Remote Supabase Execution:** **NO-GO** (Requires owner approval and external Query 8 trigger export)

---

## Executive Summary of Section Verdicts

| Section | Area | Verdict | Summary |
|---|---|---|---|
| 1 | Actor Identity Security | **PARTIAL** | All 10 Python/transaction-scoped checks pass (`db.py`, `gateway.py`, `dependencies.py`, `worker.py`), with zero pooling leakage verified in PG 18.6; remaining risk is that `nexus.actor_*` GUCs are session-settable in PostgreSQL (not cryptographically authenticated). |
| 2 | ATLAS Query Budget Security | **PARTIAL** | Atomic 30/hour budget (`ON CONFLICT DO UPDATE`), 10-thread concurrency enforcement, non-PII `md5` audit, and `FORCE ROW LEVEL SECURITY` table protection are verified in PG 18.6. Note: future Python callers of `gw_get_*` must not use `SET TRANSACTION READ ONLY` because `gw_get_*` are `VOLATILE` and write to `agent_system.atlas_query_*`. |
| 3 | ATLAS Inference-Risk Assessment | **PARTIAL** | 30/hour budget + 7-day minimum window + k-anonymity (`>= 5`) materially reduce high-frequency differencing, **but do not completely prevent inference** across overlapping windows, filter combinations, or multi-hour slow queries. |
| 4 | Financial Access Matrix | **PASS** | Verified across all 5 canonical tables (`customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`) for `PUBLIC`, `anon`, `authenticated`, `nexus_api_role`, `nexus_worker_role`, column grants, and `SECURITY DEFINER` functions. |
| 5 | Migration & Rollback Safety | **PASS** | All migrations and rollbacks use `BEGIN; ... COMMIT;` and zero `CASCADE`; `rollback_agent_system.sql` cleanly drops `atlas_query_audit` and `atlas_query_budgets` before `DROP SCHEMA agent_system RESTRICT`. |

---

## 1. Actor Identity Security — **PARTIAL**

### Verified Call Sites & Controls
- **Single GUC Setter (`src/data_access/db.py:192,223-255`):** `PostgresUnitOfWork.set_actor_context` is the sole call site setting `nexus.actor_user_id`, `nexus.actor_role`, `nexus.actor_scope`, and `nexus.actor_customer_id`, invoked exclusively by `PostgresDatabase.unit_of_work(...)`.
- **Canonical Role Allowlist & Fail-Closed (`src/data_access/db.py:232-239`):** Rejects any `actor_role` outside `{"admin", "business_analyst", "risk_analyst", "customer", "unassigned"}`.
- **API & Worker Identity Origin:** FastAPI dependencies (`src/api/dependencies.py`) derive `IdentityContext` from verified Supabase JWT + `public.profiles`; `NexusBackgroundWorker._revalidate_task_identity` (`src/worker.py:92-100`) re-reads `public.profiles` via `agent_system.read_user_profile_status(UUID)`. Client-supplied roles/IDs cannot establish identity.
- **Tool Gateway & Fetcher Validation:** `ApprovedToolGateway.invoke` (`src/tools/gateway.py:34-63`) enforces `PermissionEngine` before binding `_ACTIVE_GATEWAY_IDENTITY` in a `ContextVar`; `PostgresReadOnlyToolSource._validate_actor_identity` (`src/data_access/live_tool_fetchers.py:72-91`) fails closed on `None`, inactive status, restricted roles, and scope mismatches.
- **Missing Context & Pooling Isolation:** `0002` (`L67-84`) returns `NULL` when `nexus.actor_*` is unset (never falls back to `admin`); `set_config(..., true)` (`is_local=true`) resets context at transaction end, verified in `tests/phase18/test_phase18_3_1_blocker_closure.py:203-218` on a reused pooled connection.
- **Remaining Risk (GUC Trust Boundary):** `nexus.actor_role` and `nexus.actor_user_id` are session-settable PostgreSQL GUCs, **not** cryptographically authenticated by PostgreSQL. Security relies on `nexus_api_login` / `nexus_worker_login` credentials remaining strictly backend-private.

---

## 2. ATLAS Query Budget Security — **PARTIAL**

- **Atomic Enforcement (`migrations/0005_phase18_2_atlas_and_public_rls.sql:65-115,152-203`):** Both `gw_get_merchant_analytics` and `gw_get_customer_segments` use `INSERT INTO agent_system.atlas_query_budgets ... ON CONFLICT (actor_user_id, window_bucket) DO UPDATE SET query_count = ... + 1 RETURNING query_count`. PostgreSQL row-level locking serializes concurrent requests for the same `(actor_user_id, date_trunc('hour', NOW()))`, raising `54000` when `v_query_count > 30`.
- **Hourly Window Reset & Rollback:** `window_bucket` is `date_trunc('hour', NOW())`, resetting naturally each hour; failed validations run *before* the `INSERT`, and budget-exceeded (`54000`) or rolled-back transactions do not corrupt `query_count`.
- **Non-PII Audit & Permissions:** `agent_system.atlas_query_audit` records `(actor_user_id, actor_role, function_name, md5(...))` with zero PII and zero result rows. Both `atlas_query_budgets` and `atlas_query_audit` have `FORCE ROW LEVEL SECURITY` and `REVOKE ALL FROM PUBLIC`, denying direct `SELECT`/`INSERT`/`UPDATE`/`DELETE` to `nexus_api_login`.
- **Architectural Finding (`SET TRANSACTION READ ONLY`):** Because `gw_get_*` are `VOLATILE` and write to `agent_system.atlas_query_*`, any future Python caller must execute them in a `READ WRITE` transaction (unlike `PostgresReadOnlyToolSource._query_gateway` at `src/data_access/live_tool_fetchers.py:143`, which executes `SET TRANSACTION READ ONLY` for `0003` `STABLE` functions).
- **Test Evidence (Previously Executed in Phase 18.3.1):** `tests/phase18/test_phase18_3_1_blocker_closure.py` (**11 passed** PG 18.6 suite; **548 passed, 8 skipped** offline) verified 10-thread concurrency (`5` pass / `5` fail at `25/30`), independent `admin` budget, direct table denial, and `32`-char `md5` audit fingerprints.

---

## 3. ATLAS Inference-Risk Assessment — **PARTIAL**

- **Material Reduction:** The 30/hour per-actor budget, 7-day minimum date window (`(p_end_date - p_start_date) >= 6`), `p_min_cohort_size` in `5..1000`, and `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size` block high-volume automated differencing and `< 5` cohort disclosure.
- **Remaining Attacks (Not Completely Prevented):** Within 30 queries/hour (or across multiple hours), an authorized `business_analyst` can still issue overlapping 7-day windows (`[Jan 1..Jan 7]` vs `[Jan 2..Jan 8]`) or slightly varied `category`/`merchant_city`/`segment_name` filters to infer cohort deltas.
- **Further Recommendations:** Snap `p_start_date`/`p_end_date` to fixed calendar buckets (e.g., ISO weeks/months) or add differential noise/query-history overlap detection if stricter privacy guarantees are required.

---

## 4. Financial Access Matrix — **PASS**

Verified across `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`, `PHASE16_RLS_MIGRATION_DRAFT.sql`, `0003`, `0004`, and `0005` for the 5 canonical tables (`public.customers`, `public.accounts`, `public.transactions`, `public.fraud_alerts`, `public.merchants`):
- `ADMIN`: `SELECT` only on all 5 tables.
- `BUSINESS_ANALYST`: `SELECT` only on `public.merchants`; denied on the other 4.
- `RISK_ANALYST`, `CUSTOMER`, `UNASSIGNED`, `ANONYMOUS` (`anon`): Denied all 5 tables (zero grants for `anon`/`PUBLIC`, zero matching RLS policies for `authenticated`/`nexus_*_role`, zero column-level DML/REFERENCES/TRIGGER grants).

---

## 5. Migration & Rollback Safety — **PASS**

- All migrations (`0001`–`0005`, `PHASE16_*`) and rollbacks (`scripts/db/rollback_*.sql`, `PHASE16_RLS_ROLLBACK_DRAFT.sql`) are transaction-wrapped (`BEGIN; ... COMMIT;`) with zero `CASCADE`.
- `scripts/db/rollback_agent_system.sql:19-20` drops `agent_system.atlas_query_audit` and `agent_system.atlas_query_budgets` in dependency order before `DROP SCHEMA IF EXISTS agent_system RESTRICT;`.
