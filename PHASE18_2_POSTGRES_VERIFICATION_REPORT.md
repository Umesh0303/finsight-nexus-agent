# Phase 18.2 — Disposable PostgreSQL 18.6 Verification Report

**Verdict:** **PASS** (Local SQL drafts and disposable PostgreSQL 18.6 verification passed)  
**Remote Supabase Execution:** **NO-GO** (No remote Supabase connection, SQL execution, Render deployment, or Git push occurred)

---

## 1. Environment & Isolation

- **Database Engine:** Disposable local PostgreSQL 18.6 (`C:\Program Files\PostgreSQL\18\bin\initdb.exe` and `pg_ctl.exe`) on `127.0.0.1:<ephemeral_port>` inside a temporary directory deleted on teardown.
- **Test Suite:** `tests/phase18/test_phase18_2_postgres_security.py::test_phase18_2_migrations_and_rollback`
- **Gating:** Runs only when `NEXUS_RUN_LOCAL_PG_TESTS=1`; never connects to production Supabase.
- **Note on Earlier Canceled Runs:** Earlier runs (`task-2169`, `task-2188`, `task-2209`) were canceled or hung on Windows due to `pg_ctl.exe start` inheriting `subprocess.PIPE` handles; switching `_run_pg_cmd` to `subprocess.DEVNULL` resolved the hang cleanly without weakening any test assertion.

---

## 2. Verification Results (Latest Run After Final Edits)

| Check | Command | Result |
|---|---|---|
| Disposable PG 18.6 Security Suite | `$env:NEXUS_RUN_LOCAL_PG_TESTS='1'; .venv\Scripts\python.exe -m pytest tests\phase18\test_phase18_2_postgres_security.py -v` | **1 passed, 0 failed, 0 skipped** (12.01s) |
| Full Offline Test Suite | `.venv\Scripts\python.exe -m pytest -q` | **542 passed, 0 failed, 6 skipped** (45.43s; skipped = PG-gated tests) |
| Ruff Lint | `.venv\Scripts\ruff.exe check src tests` | **Passed** (`All checks passed!`) |
| Mypy Type Check | `.venv\Scripts\mypy.exe src` | **Passed** (`Success: no issues found in 105 source files`) |
| Python Compilation | `.venv\Scripts\python.exe -m compileall -q src tests` | **Passed** (exit code 0) |
| Git Whitespace Check | `git diff --check` | **Passed** (exit code 0) |

---

## 3. Security Invariants Verified in PostgreSQL 18.6

1. **ACL Reconciliation:** `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` revoked all `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, and `TRIGGER` privileges on `public.customers`, `accounts`, `transactions`, `fraud_alerts`, and `merchants` from `anon`, `authenticated`, and `PUBLIC` at both table and column levels (`information_schema.table_privileges` and `information_schema.column_privileges` verified empty).
2. **Full Migration Sequence:** `PHASE16_RLS_MIGRATION_DRAFT.sql` -> `0001` -> `0002` -> `0003` -> `0004` -> `0005` executed cleanly in sequence.
3. **API & Worker Role Separation:** `nexus_api_login` belongs exclusively to `nexus_api_role`; `nexus_worker_login` belongs exclusively to `nexus_worker_role`; both have `rolcanlogin = true`, `rolsuper = false`, `rolbypassrls = false`.
4. **Migration 0002 RLS:** `risk_analyst` is denied `INSERT` on `agent_system.agent_tasks` (`InsufficientPrivilege`); `business_analyst` can insert/read own tasks; `nexus_worker_login` with `nexus.is_worker = 'true'` can read tasks.
5. **Phase 16 Financial Matrix (`0003` + `0005`):**
   - `admin`: read-only `SELECT` across all 5 `public` financial tables; `DELETE` rejected (`InsufficientPrivilege`).
   - `business_analyst`: `SELECT` on `public.merchants` only; 0 rows on `customers`, `accounts`, `transactions`, `fraud_alerts`.
   - `risk_analyst`, `customer`, `unassigned`: 0 rows across all 5 tables.
6. **ATLAS Aggregate Gateway (`0005`):**
   - `gw_get_merchant_analytics` and `gw_get_customer_segments` succeed for `business_analyst`, return schema-aligned non-PII columns, enforce k-anonymity (`vip` cohort size 2 suppressed; `retail` cohort size 6 returned), reject `min_cohort_size` `< 5` or `> 1000`, reject `limit > 200`, reject `start_date > end_date`, and reject `risk_analyst`/`customer`/`unassigned` with `InsufficientPrivilege`.
7. **Public Function Hardening (`0004`):** `anon` `EXECUTE` revoked on `handle_rag_document_updated_at()`, `normalize_canonical_customer_id(text)`, and `current_authenticated_customer_id()`; `authenticated` retains `EXECUTE` on the two RLS helpers; `UPDATE public.rag_documents` as `authenticated` fires `trg_rag_documents_updated_at` and advances `updated_at`.
8. **Clean Rollback Without `CASCADE`:** `rollback_phase18_2_public_policies.sql` -> `rollback_agent_system.sql` -> `rollback_nexus_roles.sql` -> `PHASE16_RLS_ROLLBACK_DRAFT.sql` removes `agent_system`, all `nexus_*` roles/logins, and `p_nexus_*` policies cleanly while preserving `public.profiles` and `public.rag_documents`.
