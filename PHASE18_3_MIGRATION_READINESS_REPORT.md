# PHASE 18.3 — Migration Readiness and Pre-Execution Security Review

**Audit Mode:** Strictly Read-Only (Zero edits to source, SQL, migration, test, or rollback files; zero remote Supabase connections, deployments, or Git commits/pushes)  
**Overall Readiness Verdict:** **READY WITH CONDITIONS** *(Ready for a separately authorized staging execution review; **remote Supabase execution remains NO-GO** until explicit owner approval and conditions below are addressed)*

---

## 1. Executive Summary & Independent Section Verdicts

| # | Audit Dimension | Verdict | Summary |
|---|---|---|---|
| 1 | Migration ordering and dependencies | **PASS** | Explicit forward sequence (`PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT` -> `PHASE16_RLS_MIGRATION_DRAFT` -> `0001` -> `0002` -> `0003` -> `0004` -> `0005`) verified in disposable PG 18.6. |
| 2 | Database roles and privileges | **PASS** | `nexus_api_role`/`nexus_worker_role` (`NOLOGIN`) and `nexus_api_login`/`nexus_worker_login` (`LOGIN`, non-superuser, `rolbypassrls = false`) are strictly separated; cross-role `SET ROLE` fails with `InsufficientPrivilege`. |
| 3 | API/worker identity separation | **PASS** | `Settings` (`worker_database_url` required in staging/prod worker mode), `PostgresDatabase`, `src/main.py` (`lifespan`), and `src/worker.py` enforce role-separated startup verification. |
| 4 | Trusted actor identity | **PARTIAL** | **Secure under documented trust assumptions**: Python derives identity exclusively from verified JWT/`profiles` or worker profile revalidation, but PostgreSQL `nexus.actor_role` / `nexus.actor_user_id` are session-settable GUCs (safe only while backend DB credentials remain private). |
| 5 | ATLAS inference protection | **PARTIAL** | K-anonymity (`>= 5`), 7-day minimum date window, `limit` (`1..200`), and `actor_user_id IS NOT NULL` are implemented, but overlapping date windows, repeated slightly different filter combinations, concurrent requests, SQL-level query audit, and per-actor query budgets are missing. |
| 6 | Financial access matrix | **PASS** | Verified across grants and RLS for all 5 actual FinSight tables (`customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`). Note: `payment_methods` does not exist in FinSight's verified schema. |
| 7 | Trigger preservation | **PARTIAL** | 4 synthetic triggers (`trg_rag_documents_updated_at`, `trg_rag_audit_immutable`, `trg_login_history_immutable`, `trg_profiles_protect`) passed in PG 18.6; 9 of 13 live Query 8 triggers are not exported in the repository. |
| 8 | Existing-object preservation | **PASS** | Zero `CASCADE`, zero `DROP` of `public` tables/triggers/policies; `profiles` and RAG protections remain intact. |
| 9 | Rollback safety | **PASS** | Reverse-dependency rollback (`rollback_phase18_2_public_policies` -> `rollback_agent_system` -> `rollback_nexus_roles` -> `PHASE16_RLS_ROLLBACK_DRAFT`) executes cleanly using `RESTRICT` without `CASCADE`. |
| 10 | Test coverage and evidence quality | **PARTIAL** | 7 PG 18.6 tests and 545 offline tests passed in Phase 18.2.2; migration re-execution idempotency, 9 of 13 live triggers, and concurrent ATLAS inference remain untested. |

---

## 2. Scope and Limitations

- **Inspected Artifacts:** `migrations/0001`–`0005`, `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`, `PHASE16_RLS_MIGRATION_DRAFT.sql`, `PHASE16_RLS_ROLLBACK_DRAFT.sql`, `scripts/db/rollback_*.sql`, `src/config/settings.py`, `src/data_access/db.py`, `src/main.py`, `src/worker.py`, `src/api/dependencies.py`, `src/tools/gateway.py`, `src/agents/atlas/contracts.py`, `tests/phase16/*`, `tests/phase18/*`, and Phase 16.25–18.2.3 reports.
- **Limitations:** No SQL was executed against remote Supabase, no new tests were executed during this read-only audit, and the exact SQL definitions of 9 of the 13 live Supabase triggers from Query 8 are not present in the repository.

---

## 3. Migration Dependency & Execution Order Analysis

Filenames alone do not establish full execution order; the actual dependency chain is:

1. `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` — Revokes table/column DML, `REFERENCES`, `TRIGGER`, and `anon`/`PUBLIC` `SELECT` on the 5 `public` financial tables (`L22-38`). Must run **before** `PHASE16_RLS_MIGRATION_DRAFT.sql` because Preflight 1 (`L27-97`) aborts if any `PUBLIC`/`anon`/`authenticated` write/reference/trigger grant remains.
2. `PHASE16_RLS_MIGRATION_DRAFT.sql` — Enables RLS (without `FORCE`) on the 5 `public` tables (`L224-228`), grants `SELECT` to `authenticated` (`L252-256`), and creates 5 `authenticated` policies (`admin` all 5; `business_analyst` `merchants` only; `customer`/`risk_analyst`/`unassigned` denied; `L262-330`).
3. `migrations/0001_milestone1_agent_system_core.sql` — Creates `agent_system` schema, `fencing_token_seq`, and 9 `agent_system` tables (`L7-221`).
4. `migrations/0002_milestone2_runtime_roles_and_rls.sql` — Depends on `0001` (`agent_system` tables) and `public.profiles`. Creates `nexus_api_role`, `nexus_worker_role`, `nexus_api_login`, `nexus_worker_login` (`L11-26`), `current_actor_*()` helpers (`L67-97`), `read_user_profile_status(UUID)` (`L100-110`), and `FORCE ROW LEVEL SECURITY` policies (`L121-292`).
5. `migrations/0003_milestone3_readonly_data_gateway.sql` — Depends on `0002` (`nexus_api_role`, `nexus_worker_role`, `current_actor_role()`). Creates 3 `SECURITY INVOKER` `admin`-only functions (`L25-110`) and grants `SELECT` on the 5 `public` tables to `nexus_api_role, nexus_worker_role` (`L115-119`).
6. `migrations/0004_phase18_2_public_function_hardening.sql` — Independent of `0001`–`0003`; revokes `PUBLIC`/`anon` `EXECUTE` on `handle_rag_document_updated_at()`, `normalize_canonical_customer_id(text)`, and `current_authenticated_customer_id()` while preserving `authenticated` `EXECUTE` on the two RLS helpers (`L8-50`).
7. `migrations/0005_phase18_2_atlas_and_public_rls.sql` — Depends on `0002` + `0003` (`nexus_*_role`, `current_actor_user_id()`, `current_actor_role()`). Adds `p_nexus_*` `SELECT` RLS policies on the 5 `public` tables (`L8-34`) and `gw_get_merchant_analytics` / `gw_get_customer_segments` (`L39-135`).

---

## 4. Role Membership & Financial Privilege Matrix

### Database Role & Membership Matrix (`0002:11-26`)

| Role | `LOGIN` | `SUPERUSER` | `BYPASSRLS` | `INHERIT` | Direct Memberships | Cross-Role `SET ROLE` |
|---|---|---|---|---|---|---|
| `nexus_api_role` | No | No | No | No | None | N/A |
| `nexus_worker_role` | No | No | No | No | None | N/A |
| `nexus_api_login` | Yes | No | No | Yes | `nexus_api_role` only | Denied `nexus_worker_role` |
| `nexus_worker_login` | Yes | No | No | Yes | `nexus_worker_role` only | Denied `nexus_api_role` |

### Financial Access Matrix (Grants + RLS Combined)

*Note: The verified FinSight schema has 5 financial tables: `public.customers`, `public.accounts`, `public.transactions`, `public.fraud_alerts`, and `public.merchants`. There is **no** `payment_methods` table in FinSight's verified schema.*

| Role | `customers` | `accounts` | `transactions` | `fraud_alerts` | `merchants` | `payment_methods` |
|---|---|---|---|---|---|---|
| `ADMIN` | `SELECT` | `SELECT` | `SELECT` | `SELECT` | `SELECT` | N/A (not in schema) |
| `BUSINESS_ANALYST` | DENY | DENY | DENY | DENY | `SELECT` | N/A (not in schema) |
| `RISK_ANALYST` | DENY | DENY | DENY | DENY | DENY | N/A (not in schema) |
| `CUSTOMER` | DENY | DENY | DENY | DENY | DENY | N/A (not in schema) |
| `UNASSIGNED` | DENY | DENY | DENY | DENY | DENY | N/A (not in schema) |
| `ANONYMOUS` (`anon`) | DENY | DENY | DENY | DENY | DENY | N/A (not in schema) |

- **Write/DDL/Trigger Privileges:** `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, and `TRIGGER` are revoked from `PUBLIC`, `anon`, and `authenticated` at both table and column levels (`PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql:22-32`). `nexus_api_role` and `nexus_worker_role` receive `SELECT` only (`0003:115-119`).

---

## 5. Runtime Identity & Trusted Actor Analysis

### Runtime Identity Findings
- **API (`src/main.py:39-41,70`, `src/data_access/db.py:47-60,116-168`):** `create_app` instantiates `PostgresDatabase(resolved_settings)` (`role="api"`) using `database_url`, and `lifespan` calls `verify_non_privileged_runtime_role()`, rejecting `postgres`, `supabase_admin`, `rolsuper`, `rolbypassrls`, and `nexus_worker_role` membership. All API dependencies (`src/api/dependencies.py:72,89,104,117,130`) share `app.state.postgres_db`.
- **Worker (`src/worker.py:231-235`, `src/config/settings.py:61-62,130-147`):** `_run_worker_main()` instantiates `PostgresDatabase(settings, role="worker")` using `worker_database_url` and verifies non-`nexus_api_role` identity before `run_forever()`. Staging/production worker mode fails closed if `worker_database_url` is empty or equals `database_url`.
- **Bypass/Fallback Paths Identified:**
  1. In `environment="development"` (non-staging/non-prod), `PostgresDatabase(..., role="worker")` falls back to `settings.database_url` if `worker_database_url` is empty (`src/data_access/db.py:52-56`), though `verify_non_privileged_runtime_role()` still rejects `nexus_api_login`.
  2. `src/worker.py:236-238` instantiates `NexusOrchestrator(permission_engine=...)` without `settings` or `postgres_db`, so live DB tools are not active in the standalone worker yet.

### Trusted Actor Identity Assessment
- **Classification:** **Secure under documented trust assumptions** (requires additional hardening if untrusted SQL access ever exists).
- **Findings:**
  - `nexus.actor_role` and `nexus.actor_user_id` (`0002:67-84`) are transaction-local GUCs (`set_config(..., true)` in `PostgresUnitOfWork.set_actor_context`, `src/data_access/db.py:173-239`), **not** cryptographically authenticated by PostgreSQL.
  - All API paths derive `IdentityContext` from verified Supabase JWT + `public.profiles`; `NexusBackgroundWorker._revalidate_task_identity` (`src/worker.py:92-100`) re-reads `public.profiles` via `read_user_profile_status(UUID)`; `ApprovedToolGateway` (`src/tools/gateway.py:52-63`) binds `IdentityContext` in a `ContextVar`. Client-supplied roles/IDs cannot influence authorization.
  - `0005` (`L57-59`, `L109-111`) rejects `current_actor_user_id() IS NULL`, which guards against unset GUCs but is **not** authentication.
- **Concrete Remediation Options (Not Implemented):**
  1. Keep `nexus_api_login` and `nexus_worker_login` strictly private to backend containers (current trust assumption).
  2. For defense-in-depth, pass a short-lived HMAC-signed actor token (using a DB-stored or `pgcrypto` key) into `set_config('nexus.actor_sig', ..., true)` verified inside `current_actor_role()`, or route `authenticated` PostgREST queries directly with the user's Supabase JWT.

---

## 6. ATLAS Inference-Risk Analysis

1. **Implemented & Tested Controls (`0005:39-135`):** `SECURITY DEFINER`, `STABLE`, `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO nexus_api_role, nexus_worker_role`, `admin`/`business_analyst` role check (`42501`), `current_actor_user_id() IS NOT NULL`, `p_limit` in `1..200`, `p_min_cohort_size` in `5..1000`, `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size` (small-cohort suppression), string length `1..64`, `p_start_date <= p_end_date`, and `(p_end_date - p_start_date) >= 6` (7-day minimum window on `gw_get_customer_segments`).
2. **Implemented but Insufficient Controls:** K-anonymity (`>= 5`) + 7-day minimum window do **not** prevent differencing across overlapping windows (e.g., `[Jan 1..Jan 7]` vs `[Jan 2..Jan 8]`).
3. **Missing Controls:** SQL-level query audit logging inside `gw_get_*`, per-actor query budgets, overlapping-window/repeated-filter detection, and concurrent-request differencing throttles.
4. **Recommended Remediation:** Add an `agent_system.atlas_query_audit` log + per-actor rate/budget check (or snap `p_start_date`/`p_end_date` to fixed calendar buckets such as ISO weeks/months) before exposing `gw_get_customer_segments` to broad analyst traffic.

---

## 7. Trigger & Existing-Object Preservation Matrix

Phase 16 Query 8 documented **13 enabled user-defined triggers** in live Supabase (`PHASE16_26_SUPABASE_SECURITY_REMEDIATION_DESIGN.md:15`). None of the Phase 18 migrations or rollback scripts modify, disable, or drop any existing `public` trigger, table, index, constraint, or `public.profiles` policy.

| # | Trigger / Object | Table | Migration Action | In PG 18.6 Test Schema? | Behavior Tested? | Verification Status |
|---|---|---|---|---|---|---|
| 1 | `trg_rag_documents_updated_at` | `public.rag_documents` | Preserved (`0004` revokes `PUBLIC`/`anon` `EXECUTE` only) | Yes (synthetic) | Yes | Passed (synthetic) |
| 2 | `trg_rag_audit_immutable` | `public.rag_audit` | Preserved | Yes (synthetic) | Yes | Passed (synthetic) |
| 3 | `trg_login_history_immutable` | `public.login_history` | Preserved | Yes (synthetic) | Yes | Passed (synthetic) |
| 4 | `trg_profiles_protect` | `public.profiles` | Preserved | Yes (synthetic) | Yes | Passed (synthetic) |
| 5–13 | Remaining 9 Query 8 triggers | Live Supabase `public.*` | Preserved (untouched) | **No** (not in repo) | **No** | **Not covered locally** |

*Synthetic fixture results do not constitute live Supabase verification.*

---

## 8. Migration & Rollback Safety Analysis

- **Transaction Boundaries & Partial Failure:** Every SQL file (`PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`, `PHASE16_RLS_MIGRATION_DRAFT.sql`, `0001`–`0005`, and all 4 rollback scripts) is wrapped in `BEGIN; ... COMMIT;`, so an error inside any single script rolls back that script atomically. If `0003` succeeds and `0005` fails, `nexus_api_role`/`nexus_worker_role` have `SELECT` on the 5 `public` tables with RLS enabled and zero `nexus_*` policies (default-deny / fail-closed).
- **Idempotency:** `0001`–`0005` use `IF NOT EXISTS`, `CREATE OR REPLACE`, `DROP POLICY IF EXISTS`, and `REVOKE`; however, executing `0001`–`0005` twice consecutively was **not executed** in PG 18.6 tests.
- **Rollback Safety:** `scripts/db/rollback_phase18_2_public_policies.sql` -> `scripts/db/rollback_agent_system.sql` -> `scripts/db/rollback_nexus_roles.sql` -> `PHASE16_RLS_ROLLBACK_DRAFT.sql` drops only NEXUS-owned objects and policies using `RESTRICT` and **zero `CASCADE`**, preserving `public.profiles`, `public.rag_*`, and `public.login_history`.

---

## 9. Test & Evidence Review

| Evidence | Status During This Audit | Outcome |
|---|---|---|
| Phase 18.2, 18.2.2 & Phase 16 PG 18.6 suite (`test_phase18_2_postgres_security.py`, `test_phase18_2_2_remediation.py`, `test_live_postgres_rls.py`) | **Previously executed & documented** (Phase 18.2.2) | **7 passed, 0 failed, 0 skipped** (16.20s) |
| Full offline suite (`pytest -q`) | **Previously executed & documented** (Phase 18.2.2) | **545 passed, 0 failed, 7 skipped** (38.54s) |
| `ruff`, `mypy`, `compileall`, `git diff --check` | **Previously executed & documented** (Phase 18.2.2) | All passed (exit code 0) |
| Remote Supabase tests | **Not executed** | Blocked (`NO-GO`) |
| Migration re-execution idempotency, 9 of 13 live triggers, concurrent ATLAS inference | **Not covered** | Requires staging verification / future hardening |

---

## 10. Required Remediation Before Staging Execution & Final Decision

1. **Provision distinct `DATABASE_URL` (`nexus_api_login`) and `WORKER_DATABASE_URL` (`nexus_worker_login`)** in staging/production environments.
2. **Export and verify the 9 remaining live Supabase trigger definitions from Query 8** against a staging clone or pre-execution checklist.
3. **Run an idempotency test** (executing `0001`–`0005` twice in disposable PG 18.6) during staging preparation.
4. **Decide on ATLAS query budgets / calendar-bucket snapping** before broad `business_analyst` rollout of `gw_get_customer_segments`.

**Final Decision:** **READY WITH CONDITIONS** for a separately authorized staging execution review. **Remote Supabase execution remains NO-GO.**
