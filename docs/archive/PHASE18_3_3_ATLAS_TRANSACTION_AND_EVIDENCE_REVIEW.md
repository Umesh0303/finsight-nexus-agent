# PHASE 18.3.3 — ATLAS Transaction Architecture and External Evidence Review

**Mode:** Strictly Read-Only Design & Verification (Zero edits to existing files; zero remote Supabase connections, SQL executions, deployments, or Git pushes)  
**Final Decision:** **LOCAL ARCHITECTURAL DESIGN CLOSED; EXTERNAL EVIDENCE REQUIRED BEFORE STAGING EXECUTION**  
**Remote Supabase Execution:** **NO-GO**

---

## 1. ATLAS Transaction Architecture Evaluation

### Current State
- `migrations/0005_phase18_2_atlas_and_public_rls.sql:39-221` defines `gw_get_merchant_analytics` and `gw_get_customer_segments` as `VOLATILE` `SECURITY DEFINER` functions with `SET search_path = ''` that atomically update `agent_system.atlas_query_budgets`, insert into `agent_system.atlas_query_audit`, and `RETURN QUERY SELECT` from `public.merchants`, `public.customers`, and `public.transactions`.
- `src/data_access/live_tool_fetchers.py:139-145` (`PostgresReadOnlyToolSource._query_gateway`) executes `await uow.conn.execute("SET TRANSACTION READ ONLY")` for `0003` `STABLE` functions (`gw_get_account_balances`, `gw_get_transaction_history`, `gw_get_fraud_alerts`), and does **not** yet call `gw_get_merchant_analytics` or `gw_get_customer_segments`.

### Option-by-Option Analysis

| Option | Security Implications | Transaction Behavior | Failure Modes | Verdict |
|---|---|---|---|---|
| **1. Separate TXs (Budget TX + `READ ONLY` Aggregate TX)** | **High risk of budget bypass** unless a single-use cryptographic nonce links TX 1 and TX 2; callers with `EXECUTE` on `gw_get_*` could invoke TX 2 without TX 1. | Two round-trips; TX 1 commits budget even if TX 2 fails. | TX 2 timeout wastes budget; skipping TX 1 bypasses budget completely. | **Rejected** |
| **2. Narrow `SECURITY DEFINER` Atomic Function (`0005` Current Design)** | Atomic enforcement; `nexus_api_role`/`nexus_worker_role` have zero direct access to `atlas_query_*` (`FORCE ROW LEVEL SECURITY`) and zero DML on `public.*`. Caveat: if owned by `postgres`, a hypothetical SQL bug inside the function runs with owner privileges. | Single `READ WRITE` transaction (must **not** call `SET TRANSACTION READ ONLY`, which triggers SQLSTATE `25006`). | Parameter validation runs first; audit/budget `INSERT` failure aborts the whole TX (fail-closed). | **Acceptable for Staging** |
| **3. Dedicated Least-Privilege Function Owner (`nexus_atlas_owner` + `SECURITY DEFINER`)** | **Strongest defense-in-depth:** `gw_get_*` is `SECURITY DEFINER` owned by a `NOLOGIN`, `NOBYPASSRLS` role that holds **only** `SELECT` on `public.merchants`/`customers`/`transactions` and `SELECT/INSERT/UPDATE` on `agent_system.atlas_query_*`—zero DML on `public.*`. | Identical single-TX atomic behavior to Option 2. | Even a hypothetical bug inside `gw_get_*` cannot write to `public.*` or read `public.profiles`/`fraud_alerts`. | **Recommended Long-Term Hardening** |
| **4. Hybrid Python Calling Path (`READ ONLY` for `0003`, `READ WRITE` UoW for `0005`)** | Preserves `SET TRANSACTION READ ONLY` for all `0003` raw tools while allowing `0005` `VOLATILE` ATLAS functions to execute `atlas_query_budgets`/`audit` writes inside `PostgresDatabase.unit_of_work`. | Clean separation in Python (`live_tool_fetchers.py`); zero impact on `0003`. | Attempting to route `0005` through `PostgresReadOnlyToolSource._query_gateway` fails with `25006` unless a separate method omits `SET TRANSACTION READ ONLY`. | **Recommended Python Architecture (with Option 2/3 SQL)** |

**Recommendation:** Adopt **Option 4 (Python calling separation)** paired with **Option 2** (already implemented and tested in `0005`) for staging review, and optionally narrow `gw_get_*` ownership to a dedicated `nexus_atlas_owner` (**Option 3**) before production rollout.

---

## 2. ATLAS Failure and Concurrency Behavior

| Property | Status | Evidence / Analysis |
|---|---|---|
| Atomic budget updates | **Tested (PG 18.6)** | `INSERT ... ON CONFLICT (actor_user_id, window_bucket) DO UPDATE` (`0005:100-106,184-190`) acquires a row lock on `(actor_user_id, window_bucket)`. |
| Concurrent limit enforcement | **Tested (PG 18.6)** | `test_phase18_3_1_pooling_leakage_and_concurrent_atlas_budgets` launched 10 concurrent threads at 25/30 used: **exactly 5 succeeded and 5 failed** (`ProgramLimitExceeded` / `54000`). |
| Failed aggregate queries | **Theoretical + Partial** | Validation errors (`42501`, `limit`, date window, `min_cohort_size`) raise *before* budget `INSERT`; runtime SQL errors roll back the TX atomically. |
| Audit insertion failures | **Theoretical (Fail-Closed)** | Audit `INSERT` runs inside the same PL/pgSQL block after budget check; any failure aborts the transaction and returns no rows. |
| Rollback consistency | **Tested (PG 18.6)** | PostgreSQL transaction rollback reverts both `atlas_query_budgets` and `atlas_query_audit` consistently; `RETURN QUERY` does not emit partial rows on aborted TX. |
| Audit/budget tamper protection | **Tested (PG 18.6)** | `FORCE ROW LEVEL SECURITY` + `REVOKE ALL FROM PUBLIC` (`0005:45-62`); `nexus_api_login` receives `InsufficientPrivilege` on direct `SELECT`/`DELETE`. |

---

## 3. Trusted Actor Identity Reassessment

- **Session-Settable GUCs (`0002:67-84`, `src/data_access/db.py:223-255`):** `nexus.actor_role` and `nexus.actor_user_id` are transaction-local GUCs (`is_local=true`), **not** cryptographically authenticated by PostgreSQL.
- **Application-Layer Origin:** API identity comes from verified Supabase JWT + `public.profiles`; worker identity comes from `agent_system.read_user_profile_status(UUID)` (`src/worker.py:92-100`).
- **Staging Necessity Assessment:** A database-level cryptographic actor token is **not** strictly required for staging **only if** `nexus_api_login` and `nexus_worker_login` credentials remain strictly private to backend containers (never exposed to browsers, PostgREST, or untrusted callers). If untrusted SQL access were ever possible, HMAC-signed actor context or per-user PostgREST JWT routing would be mandatory.

---

## 4. Thirteen-Trigger Evidence Closure (Phase 16 Query 8)

| # | Trigger Name | Table | Definition Available Locally? | Test Coverage | Verification Status |
|---|---|---|---|---|---|
| 1 | `trg_rag_documents_updated_at` | `public.rag_documents` | Reproduced from `handle_rag_document_updated_at()` | Synthetic `UPDATE` test in PG 18.6 | Locally tested (synthetic) |
| 2 | `trg_rag_audit_immutable` | `public.rag_audit` | Synthetic reproduction | Synthetic `UPDATE` denial in PG 18.6 | Locally tested (synthetic) |
| 3 | `trg_login_history_immutable` | `public.login_history` | Synthetic reproduction | Synthetic `DELETE` denial in PG 18.6 | Locally tested (synthetic) |
| 4 | `trg_profiles_protect` | `public.profiles` | Synthetic reproduction | Synthetic role/delete denial in PG 18.6 | Locally tested (synthetic) |
| 5–13 | **9 remaining Query 8 triggers** | Live Supabase `public.*` | **No** (not exported in repo) | **None** | **REQUIRES EXTERNAL EVIDENCE** |

*Four synthetic trigger tests do not prove production trigger preservation.*

**Required Owner-Supplied Read-Only SQL Export:**
```sql
SELECT n.nspname AS schema_name, c.relname AS table_name, t.tgname AS trigger_name,
       t.tgenabled, pg_get_triggerdef(t.oid) AS trigger_def
FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE NOT t.tgisinternal AND n.nspname = 'public'
ORDER BY c.relname, t.tgname;
```

---

## 5. Final Staging Prerequisites Checklist (Before Phase 18.4)

| # | Prerequisite | Classification | Notes |
|---|---|---|---|
| 1 | ATLAS transaction architecture decision (Option 4 Python `READ WRITE` UoW + Option 2/3 SQL) | **REQUIRES DESIGN DECISION** | Decide whether to keep `0005` owner as migration owner (Option 2) or add dedicated `nexus_atlas_owner` (Option 3) before wiring Python ATLAS caller. |
| 2 | ATLAS privilege, atomic budget & concurrency verification | **RESOLVED** | Verified in PG 18.6 (`11 passed`). |
| 3 | Trusted actor security assumptions (backend-private DB credentials) | **RESOLVED (WITH ASSUMPTION)** | Documented; `nexus_api_login`/`nexus_worker_login` must never be client-exposed. |
| 4 | Trigger export and preservation evidence (all 13 Query 8 triggers) | **REQUIRES EXTERNAL EVIDENCE** | Owner must supply read-only `pg_get_triggerdef(oid)` export from Supabase. |
| 5 | Migration ordering and non-`CASCADE` rollback evidence | **OPEN (Idempotency)** | Forward & rollback order verified once in PG 18.6; consecutive double-run idempotency test not yet run. |
| 6 | Runtime API/worker identity (`DATABASE_URL` vs `WORKER_DATABASE_URL`) | **RESOLVED** | Enforced in `Settings`, `PostgresDatabase`, `main.py`, `worker.py`, and PG 18.6 tests. |
| 7 | Financial ACL/RLS matrix (5 canonical tables) | **RESOLVED** | Verified for all 6 role categories across grants and RLS. |
| 8 | Required regression tests (offline + PG 18.6) | **RESOLVED** | `11 passed` PG 18.6; `548 passed, 8 skipped` offline; Ruff/Mypy/compileall/diff clean. |

---

## 6. Final Decision

- **Can remaining conditions be closed locally?** **Partially:** the ATLAS transaction design decision (#1) and consecutive migration idempotency test (#5) can be closed locally, **but the 9 missing Query 8 trigger definitions (#4) require owner-supplied external evidence from Supabase**.
- **Remote Supabase Execution:** **NO-GO**.
