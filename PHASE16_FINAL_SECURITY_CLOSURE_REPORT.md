# Phase 16.5 — Final Security Closure & Findings Report

**Final Phase 16 Status:** **TECHNICALLY COMPLETE — OWNER AUDIT PENDING**  
**Migration Recommendation:** **NO-GO** for both `PHASE16_RLS_MIGRATION_DRAFT.sql` and Migration `0003` until Queries 2–8 are reviewed and the live ACL conflict from Query 1 is explicitly reconciled by the owner.

---

## 1. Locally Verified Behavior (Offline & Isolated Disposable PostgreSQL 18.6)
- **Isolated PostgreSQL 18.6 (`NEXUS_RUN_LOCAL_PG_TESTS=1 pytest tests\phase16\test_live_postgres_rls.py -v`):** **2 passed, 0 failed** (`12.43s`).
  - Verified normal migration, idempotent re-run, Customer A/B isolation, inactive/unassigned/`anon` denial, `risk_analyst` denial across all 5 tables, `business_analyst` denial on the 4 financial tables, `admin` read-only access, DML (`42501`) rejection, `REFERENCES`/`TRIGGER` preflight aborts, `is_admin() OR true` tampered-policy rejection, `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` reconciliation, `public.profiles` preservation, and `CASCADE`-free rollback.
- **Offline & Static-SQL Pytest Suite (`pytest -q`):** **526 passed, 5 skipped** (`3` Phase 10 DB tests + `2` Phase 16 live PG tests skipped without env vars).
- **Ruff (`ruff check src tests`):** `All checks passed!`
- **Mypy (`mypy src`):** `Success: no issues found in 104 source files`
- **Python Compilation (`python -m compileall -q src tests`) & `git diff --check`:** Passed (`0`).

> **Note on Policy Validation:** Preflight 2 performs normalized textual/structural validation of `pg_policies.qual`, `cmd`, `permissive`, `roles`, and `with_check` (explicitly rejecting `is_admin() OR true`, `risk_analyst`, and `OR` clauses on customer policies) and fails closed on mismatch; it is not full SQL AST equivalence.

---

## 2. Actual Live Supabase Evidence Received
1. **Query 1 (`information_schema.table_privileges`):** Confirmed `anon` and `authenticated` currently hold `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `SELECT`, `REFERENCES`, and `TRIGGER` on `public.customers`, `public.accounts`, `public.transactions`, `public.fraud_alerts`, and `public.merchants`.
   - **Impact:** `PHASE16_RLS_MIGRATION_DRAFT.sql` Preflight 1 **intentionally aborts** on these grants to prevent silently breaking existing FinSight app functionality.
2. **Helper Functions (`public.is_active_user()`, `public.is_admin()`):** Confirmed both are `STABLE SECURITY DEFINER`, `SET search_path TO 'public', 'pg_temp'`, and fail closed (`RETURN false`) when `auth.uid() IS NULL` or on exception.

---

## 3. Unresolved Owner Decisions
1. **Complete Queries 2–8** of `PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql` (`column_privileges`, `pg_auth_members`, `pg_class`, `pg_policies`, `triggers`, `pg_proc`).
2. **Confirm FinSight Application Dependencies:** Verify no FinSight frontend/client flow or trigger relies on `anon` or `authenticated` `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, or `TRIGGER` on the 5 target tables.
3. **Explicitly Approve Pre-Migration ACL Reconciliation:** Only after (1) and (2) are confirmed, approve executing `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` (which preserves `public.profiles` untouched) before `PHASE16_RLS_MIGRATION_DRAFT.sql`.

---

## 4. Migration Approval Status
- **`PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`:** **NO-GO** (pending Queries 2–8 & owner dependency sign-off).
- **`PHASE16_RLS_MIGRATION_DRAFT.sql`:** **NO-GO** (blocked on Preflight 1 until Query 1 default `ALL` grants are reconciled).
- **Migration `0003` (`0003_milestone3_readonly_data_gateway.sql`):** **NO-GO**.
