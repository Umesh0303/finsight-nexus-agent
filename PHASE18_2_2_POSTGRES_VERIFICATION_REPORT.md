# PHASE 18.2.2 — Disposable PostgreSQL 18.6 Verification Report

**Verdict:** **PASS**  
**Remote Supabase Execution:** **NO-GO** (No remote Supabase connection, SQL execution, Render deployment, or Git push occurred)

---

## 1. Latest Verification Runs (After Final Edits)

| Check | Command | Result |
|---|---|---|
| Phase 18.2, 18.2.2 & Phase 16 PG 18.6 Suite | `$env:NEXUS_RUN_LOCAL_PG_TESTS='1'; .venv\Scripts\python.exe -m pytest tests\phase18\test_phase18_2_postgres_security.py tests\phase18\test_phase18_2_2_remediation.py tests\phase16\test_live_postgres_rls.py -v` | **7 passed, 0 failed, 0 skipped** (16.20s) |
| Full Offline Test Suite | `.venv\Scripts\python.exe -m pytest -q` | **545 passed, 0 failed, 7 skipped** (38.54s; skipped = PG-gated tests) |
| Ruff Lint | `.venv\Scripts\ruff.exe check src tests` | **Passed** (`All checks passed!`) |
| Mypy Type Check | `.venv\Scripts\mypy.exe src` | **Passed** (`Success: no issues found in 105 source files`) |
| Python Compilation | `.venv\Scripts\python.exe -m compileall -q src tests` | **Passed** (exit code 0) |
| Git Whitespace Check | `git diff --check` | **Passed** (exit code 0) |

---

## 2. Scenarios Verified in Disposable PostgreSQL 18.6

1. **All 6 Role Categories (`authenticated` PostgREST & `nexus_api_login`):** `admin` reads all 5 tables; `business_analyst` reads `merchants` only; `risk_analyst`, `customer`, `unassigned`, and `anon` are denied all 5 tables.
2. **Cross-Role `SET ROLE` Denial:** `nexus_api_login` cannot `SET LOCAL ROLE nexus_worker_role` (`InsufficientPrivilege`); `nexus_worker_login` cannot `SET LOCAL ROLE nexus_api_role` (`InsufficientPrivilege`).
3. **Python Runtime Identity Check (`PostgresDatabase.verify_non_privileged_runtime_role()`):** Passes for `nexus_api_login` (`role="api"`) and `nexus_worker_login` (`role="worker"`); fails closed with `RuntimeError` when DSNs are swapped.
4. **ATLAS Actor & Inference Controls:** Missing `nexus.actor_user_id` with spoofed `nexus.actor_role='admin'` is rejected (`InsufficientPrivilege`); `< 7 day` date window on `gw_get_customer_segments` raises `RaiseException`; k-anonymity suppresses cohorts `< 5`.
5. **Reproduced RAG & Profile Protections:** `rag_documents` timestamp trigger, `rag_audit` immutability trigger, `login_history` immutability trigger, and `profiles` non-admin role escalation / `DELETE` protection all remain intact.
6. **Clean Rollback Without `CASCADE`:** `rollback_phase18_2_public_policies.sql` -> `rollback_agent_system.sql` -> `rollback_nexus_roles.sql` -> `PHASE16_RLS_ROLLBACK_DRAFT.sql` completes cleanly while preserving `public.profiles`, `public.rag_audit`, and `public.login_history`.
