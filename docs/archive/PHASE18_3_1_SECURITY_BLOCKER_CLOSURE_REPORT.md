# PHASE 18.3.1 — Security Blocker Closure and Local Hardening Report

**Final Staging Execution Review Decision:** **READY FOR NEW STAGING EXECUTION REVIEW (WITH DOCUMENTED CONDITIONS)**  
**Remote Supabase Execution:** **NO-GO** (Zero remote Supabase connections, SQL executions, Render deployments, or Git commits/pushes occurred)

---

## 1. Blocker Classification Summary

| Blocker | Classification | Closure Summary |
|---|---|---|
| 1. Trusted Actor Identity Hardening | **PARTIALLY RESOLVED** | Added canonical role allowlist validation in `PostgresUnitOfWork.set_actor_context` (`src/data_access/db.py`) and verified zero pooled-connection actor leakage (`is_local=true`) + `_validate_actor_identity` fail-closed behavior in PG 18.6. PostgreSQL-layer `nexus.actor_*` GUCs remain session-settable if DB credentials were ever exposed outside backend services (safe under documented backend-private credential assumption). |
| 2. ATLAS Inference Protection | **PARTIALLY RESOLVED** | Added atomic per-actor hourly query budgets (`<= 30/hour` in `agent_system.atlas_query_budgets`) and non-PII `md5` query audit logging (`agent_system.atlas_query_audit`) in `migrations/0005_phase18_2_atlas_and_public_rls.sql`, verified under 10-thread concurrency in PG 18.6. Within the 30-query/hour budget, overlapping 7-day windows are constrained by rate/budget rather than mathematically eliminated. |
| 3. Trigger Preservation Evidence (13 Query 8 Triggers) | **REQUIRES EXTERNAL EVIDENCE** | 4 synthetic triggers were reproduced and verified locally in PG 18.6; the remaining 9 live Supabase triggers documented in Query 8 are not exported in the repository and require an owner-supplied `pg_get_triggerdef(oid)` export before staging execution. |
| 4. Financial Schema Reconciliation (`payment_methods` vs `fraud_alerts`) | **RESOLVED** | Verified zero `payment_methods` references in `src/` or `migrations/`. Canonical FinSight 5-table financial schema is `public.customers`, `public.accounts`, `public.transactions`, `public.fraud_alerts`, and `public.merchants`. |

---

## 2. Modified & Added Files

| File | Reason |
|---|---|
| `migrations/0005_phase18_2_atlas_and_public_rls.sql` | Added `agent_system.atlas_query_budgets` & `agent_system.atlas_query_audit` (`FORCE ROW LEVEL SECURITY`, `REVOKE ALL FROM PUBLIC`), switched `gw_get_merchant_analytics` & `gw_get_customer_segments` to `VOLATILE` to atomically enforce `<= 30` queries/hour/actor (`ERRCODE = '54000'`) and log non-PII `md5` query fingerprints. |
| `scripts/db/rollback_agent_system.sql` | Added `DROP TABLE IF EXISTS agent_system.atlas_query_audit;` and `DROP TABLE IF EXISTS agent_system.atlas_query_budgets;` before `DROP SCHEMA IF EXISTS agent_system RESTRICT;` (zero `CASCADE`). |
| `src/data_access/db.py` | Added canonical role allowlist validation (`admin`, `business_analyst`, `risk_analyst`, `customer`, `unassigned`) in `PostgresUnitOfWork.set_actor_context`. |
| `tests/phase18/test_phase18_2_2_remediation.py` | Updated static assertion for `v_actor_id UUID := agent_system.current_actor_user_id();` in `0005`. |
| `tests/phase18/test_phase18_3_1_blocker_closure.py` | Added offline and PG 18.6 regression tests for invalid `actor_role`, `_validate_actor_identity` fail-closed checks, pooled-connection actor-context reset, direct `atlas_query_*` denial, 10-thread concurrent budget enforcement (`5` pass / `5` fail at 25/30), independent admin budget, non-PII audit fingerprints, and clean rollback. |

---

## 3. Complete 13-Trigger Preservation Inventory (Phase 16 Query 8)

| # | Trigger | Original Table | Repository Definition | Local Fixture | Behavior Tested | Status |
|---|---|---|---|---|---|---|
| 1 | `trg_rag_documents_updated_at` | `public.rag_documents` | Reproduced from `handle_rag_document_updated_at()` | Yes (synthetic) | Yes (`updated_at` advances) | Locally tested (synthetic) |
| 2 | `trg_rag_audit_immutable` | `public.rag_audit` | Synthetic immutability reproduction | Yes (synthetic) | Yes (`UPDATE` rejected) | Locally tested (synthetic) |
| 3 | `trg_login_history_immutable` | `public.login_history` | Synthetic immutability reproduction | Yes (synthetic) | Yes (`DELETE` rejected) | Locally tested (synthetic) |
| 4 | `trg_profiles_protect` | `public.profiles` | Synthetic role/delete guard reproduction | Yes (synthetic) | Yes (role escalation & `DELETE` rejected) | Locally tested (synthetic) |
| 5–13 | 9 remaining Query 8 triggers | Live Supabase `public.*` | **Missing** (not exported in repo) | No | No | **REQUIRES EXTERNAL EVIDENCE** |

**Required External Evidence (Read-Only SQL Export for Owner to Run Before Staging):**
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

## 4. Newly Executed Verification Results (After Final Edits)

| Check | Command | Result |
|---|---|---|
| Phase 18.2, 18.2.2, 18.3.1 & Phase 16 PG 18.6 Suite | `$env:NEXUS_RUN_LOCAL_PG_TESTS='1'; .venv\Scripts\python.exe -m pytest tests\phase18\test_phase18_2_postgres_security.py tests\phase18\test_phase18_2_2_remediation.py tests\phase18\test_phase18_3_1_blocker_closure.py tests\phase16\test_live_postgres_rls.py -v` | **11 passed, 0 failed, 0 skipped** (52.50s) |
| Full Offline Test Suite | `.venv\Scripts\python.exe -m pytest -q` | **548 passed, 0 failed, 8 skipped** (47.16s; skipped = PG-gated tests) |
| Ruff Lint | `.venv\Scripts\ruff.exe check src tests` | **Passed** (`All checks passed!`) |
| Mypy Type Check | `.venv\Scripts\mypy.exe src` | **Passed** (`Success: no issues found in 105 source files`) |
| Python Compilation | `.venv\Scripts\python.exe -m compileall -q src tests` | **Passed** (exit code 0) |
| Git Whitespace Check | `git diff --check` | **Passed** (exit code 0) |

*(Previously documented Phase 18.2.2 results: `7 passed` PG 18.6, `545 passed, 7 skipped` offline.)*
