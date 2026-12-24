# PHASE 18.2.3 — Final Runtime Identity and Database Security Audit

**Audit Mode:** Strictly Read-Only (Zero edits to existing source, SQL, migration, test, or rollback files)  
**Phase 18.3 Migration-Readiness Review Decision:** **READY FOR PHASE 18.3 REVIEW (WITH DOCUMENTED CONDITIONS)**  
**Remote Supabase Execution:** **NO-GO** (Do not authorize remote execution in this phase)

---

## Executive Summary of Section Verdicts

| Section | Area | Verdict | Summary |
|---|---|---|---|
| 1 | API Database Identity | **PASS** | `src/main.py` instantiates `PostgresDatabase(resolved_settings)` (`role="api"`), calls `verify_non_privileged_runtime_role()` at startup, and fails closed on `postgres`, `supabase_admin`, superuser, `rolbypassrls`, or `nexus_worker_role` membership. |
| 2 | Worker Database Identity | **PASS** | `src/worker.py` instantiates `PostgresDatabase(settings, role="worker")` using `worker_database_url`, verifies identity before `run_forever()`, fails closed on `nexus_api_role` membership, and never logs credentials. |
| 3 | Trusted Actor Identity | **PARTIAL** | Application-layer identity is strictly derived from verified JWT/profile or worker profile revalidation, **but** at the PostgreSQL layer `nexus.actor_role` and `nexus.actor_user_id` are session-settable GUCs (not cryptographically authenticated by Postgres); `IS NOT NULL` is a structural guard, not authentication. |
| 4 | ATLAS Inference Controls | **PARTIAL** | K-anonymity (`>= 5`), `limit` (`1..200`), and 7-day minimum window are enforced, **but** overlapping date windows, repeated slightly different filter combinations, and concurrent-request differencing are not blocked (no query budgets or SQL-level query audit). |
| 5 | Financial Access Matrix | **PASS** | All 6 role categories (`admin`, `business_analyst`, `risk_analyst`, `customer`, `unassigned`, `anon`) match the required matrix across both PostgreSQL grants and RLS policies (`authenticated` and `nexus_api_role`/`nexus_worker_role`). |
| 6 | Trigger Preservation | **PARTIAL** | 4 synthetic triggers (`rag_documents`, `rag_audit`, `login_history`, `profiles`) were reproduced and passed in PG 18.6; the remaining 9 of 13 live Supabase triggers from Query 8 are not present in local fixtures and remain unverified locally. |
| 7 | Migration Sequence | **PASS** | Forward sequence (`ACL reconciliation -> Phase 16 RLS -> 0001 -> 0002 -> 0003 -> 0004 -> 0005`) and rollback sequence (`rollback_phase18_2_public_policies -> rollback_agent_system -> rollback_nexus_roles -> PHASE16_RLS_ROLLBACK_DRAFT`) execute cleanly without `CASCADE` and preserve `public` objects. |

---

## 1. API Database Identity — **PASS**

- **Instantiation (`src/main.py:70`):** `create_app` creates `postgres_db = PostgresDatabase(resolved_settings)` (`role="api"` default) and stores it on `app.state.postgres_db`.
- **Dependencies (`src/api/dependencies.py:72,89,104,117,130`):** All repository and orchestrator dependencies reuse `app.state.postgres_db`; no separate privileged `PostgresDatabase` is instantiated in the API.
- **Connection & Startup Verification (`src/main.py:39-41`, `src/data_access/db.py:51-60,116-168`):**
  - `role="api"` reads `settings.database_url.get_secret_value()`.
  - `lifespan` calls `await db.open()` then `await db.verify_non_privileged_runtime_role()`.
  - `verify_non_privileged_runtime_role()` rejects `postgres`, `supabase_admin`, `rolsuper`, `rolbypassrls`, and rejects `nexus_worker_login` or `pg_has_role(current_user, 'nexus_worker_role', 'member')`.
- **Test Evidence:** `tests/phase18/test_phase18_2_2_remediation.py:456-484` verified against PG 18.6 that `role="api"` passes with `nexus_api_login` and raises `RuntimeError` with `nexus_worker_login`.

---

## 2. Worker Database Identity — **PASS**

- **Instantiation & Pre-Task Verification (`src/worker.py:231-235`):** `_run_worker_main()` creates `db = PostgresDatabase(settings, role="worker")`, opens the pool, and executes `role_name = await db.verify_non_privileged_runtime_role()` **before** constructing `NexusBackgroundWorker` or calling `worker.run_forever()`.
- **DSN Separation (`src/config/settings.py:61-62,130-147`, `src/data_access/db.py:52-57`):**
  - `Settings` enforces in `staging`/`production` with `persistence_backend="postgres"` and `task_execution_mode="worker"` that `worker_database_url` is non-empty and distinct from `database_url`.
  - `PostgresDatabase(..., role="worker")` uses `settings.worker_database_url.get_secret_value()` (falling back to `database_url` only in `development`/tests when `worker_database_url` is empty).
  - `verify_non_privileged_runtime_role()` rejects `nexus_api_login` or `pg_has_role(current_user, 'nexus_api_role', 'member')`.
- **Credential Logging:** `SecretStr` masks DSNs; `src/worker.py:235` logs only `runtime_role=role_name`.
- **Observation:** `src/worker.py:236-238` constructs `NexusOrchestrator(permission_engine=...)` without passing `settings` or `postgres_db`, so live DB tool fetchers are not wired into the standalone worker yet.

---

## 3. Trusted Actor Identity — **PARTIAL**

### Explicit Answers to Audit Questions
1. **Can a database caller set `nexus.actor_role` to `admin`?** **Yes** — if a caller has direct SQL access to a `nexus_api_login` or `nexus_worker_login` session, `SELECT set_config('nexus.actor_role', 'admin', true)` sets `agent_system.current_actor_role()` to `'admin'`.
2. **Can a database caller set `nexus.actor_user_id` to another user's ID?** **Yes** — in a raw SQL session on those login roles, `set_config('nexus.actor_user_id', '<other-uuid>', true)` is possible.
3. **Does `SET LOCAL ROLE` establish the actor's application role?** **No** — the DB session remains `nexus_api_login` / `nexus_worker_login`; application roles (`admin`, `business_analyst`, etc.) are carried in transaction-local `nexus.actor_*` GUCs set by `PostgresUnitOfWork.set_actor_context` (`src/data_access/db.py:173-239`).
4. **Is actor identity derived from verified JWT/profile data or trusted worker task records?** **Yes (at the Python application layer)** — API dependencies verify the Supabase JWT + `public.profiles`; `NexusBackgroundWorker._revalidate_task_identity` (`src/worker.py:92-100`) re-reads `public.profiles` via `agent_system.read_user_profile_status(UUID)`; `ApprovedToolGateway` (`src/tools/gateway.py:52-63`) binds the verified `IdentityContext` in a `ContextVar`.
5. **Can a client-supplied actor ID or role affect authorization?** **No** — client-supplied role/customer_id values are ignored by FastAPI auth, `ApprovedToolGateway`, and `PostgresUnitOfWork.set_actor_context`.
6. **Can a caller execute ATLAS functions without a trusted actor context?** **No (for unset GUCs)** — `0005` (`L57-59`, `L109-111`) rejects `agent_system.current_actor_user_id() IS NULL`. However, checking `IS NOT NULL` is only a structural guard against missing context, **not** database-level cryptographic authentication.

**Security Boundary Note:** The `nexus.actor_*` GUC design is safe **only** as long as `nexus_api_login` and `nexus_worker_login` credentials remain strictly private to the NEXUS API and worker backends and no raw SQL injection path exists.

---

## 4. ATLAS Inference Controls — **PARTIAL**

- **Implemented Controls (`migrations/0005_phase18_2_atlas_and_public_rls.sql:39-135`):**
  - `SECURITY DEFINER`, `STABLE`, `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO nexus_api_role, nexus_worker_role`.
  - Role check (`admin`, `business_analyst` only; raises `42501`), `current_actor_user_id() IS NOT NULL`.
  - `gw_get_merchant_analytics`: `p_limit` in `1..200`, `p_start_date <= p_end_date`, `category`/`merchant_city` length `1..64`, zero PII.
  - `gw_get_customer_segments`: `p_min_cohort_size` in `5..1000`, `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size` (small-cohort suppression), `p_start_date <= p_end_date`, `(p_end_date - p_start_date) >= 6` (7-day minimum window), zero PII.
- **Unmitigated Inference Vectors (Recommendations, Not Yet Implemented):**
  - **Overlapping date windows** (e.g., shifting a 7-day window by 1 day) are not blocked.
  - **Repeated slightly different filter combinations** (`p_category` + `p_merchant_city`, `p_segment_name` + shifting dates) are not blocked.
  - **No SQL-level query audit logging**, **no per-user query budget**, and **no concurrent-request differencing throttle** exist inside `gw_get_*`.

---

## 5. Financial Access Matrix — **PASS**

Verified across both `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` + `PHASE16_RLS_MIGRATION_DRAFT.sql` (`authenticated`/`anon`) and `0003` + `0005` (`nexus_api_role`/`nexus_worker_role`):
- `ADMIN`: Read-only `SELECT` on all 5 tables.
- `BUSINESS_ANALYST`: Read-only `SELECT` on `public.merchants` only.
- `RISK_ANALYST`: Denied all 5 tables.
- `CUSTOMER`: Denied all 5 tables.
- `UNASSIGNED`: Denied all 5 tables.
- `ANONYMOUS` (`anon`): Denied all 5 tables (zero grants, zero policies).

---

## 6. Trigger Preservation (13 Audited Query 8 Triggers) — **PARTIAL**

Phase 16 Query 8 documented **13 enabled user-defined triggers** in live Supabase (`PHASE16_26_SUPABASE_SECURITY_REMEDIATION_DESIGN.md:15`). Local disposable PG 18.6 tests (`tests/phase18/test_phase18_2_2_remediation.py`) reproduced and tested **4** synthetic equivalents:

| # | Trigger / Protection | Present in Disposable Test Schema? | Behavior Tested? | Result |
|---|---|---|---|---|
| 1 | `trg_rag_documents_updated_at` (`public.rag_documents` `BEFORE UPDATE`) | Yes (synthetic) | Yes (`updated_at` advances after `0004`) | **Passed** |
| 2 | `trg_rag_audit_immutable` (`public.rag_audit` `BEFORE UPDATE OR DELETE`) | Yes (synthetic) | Yes (`UPDATE` raises `Immutable`) | **Passed** |
| 3 | `trg_login_history_immutable` (`public.login_history` `BEFORE UPDATE OR DELETE`) | Yes (synthetic) | Yes (`DELETE` raises `Immutable`) | **Passed** |
| 4 | `trg_profiles_protect` (`public.profiles` `BEFORE UPDATE OR DELETE`) | Yes (synthetic) | Yes (non-admin role change & `DELETE` rejected) | **Passed** |
| 5–13 | Remaining 9 live Supabase triggers from Query 8 | **No** (not exported in repo) | **No** | **Not covered locally** |

*Synthetic fixture results do not constitute live Supabase trigger verification.*

---

## 7. Migration Sequence — **PASS**

- **Forward Order:** `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` -> `PHASE16_RLS_MIGRATION_DRAFT.sql` -> `0001` -> `0002` -> `0003` -> `0004` -> `0005`.
- **Rollback Order:** `scripts/db/rollback_phase18_2_public_policies.sql` -> `scripts/db/rollback_agent_system.sql` -> `scripts/db/rollback_nexus_roles.sql` -> `PHASE16_RLS_ROLLBACK_DRAFT.sql`.
- **Safety:** Zero `CASCADE` statements; `public.profiles`, `public.rag_documents`, `public.rag_audit`, and `public.login_history` are preserved intact (`tests/phase18/test_phase18_2_postgres_security.py` & `tests/phase18/test_phase18_2_2_remediation.py`, **7 passed in 16.20s**).

---

## 8. Final Decision

- **Ready for Phase 18.3 Migration-Readiness Review:** **YES** — API/worker identity separation, financial ACL/RLS matrix, and clean non-`CASCADE` rollback are verified locally.
- **Conditions for Phase 18.3 Review:**
  1. Export and verify the exact 9 remaining live Supabase trigger definitions from Query 8 before any remote execution.
  2. Decide whether ATLAS requires audit-backed query budgets before enabling `gw_get_customer_segments` in production.
  3. Keep `nexus_api_login` and `nexus_worker_login` strictly isolated from untrusted callers.
- **Remote Supabase Execution:** **NO-GO** (not authorized).
