# Phase 16.3 — Isolated PostgreSQL 18.6 Live RLS Integration Test Report

**Execution Date:** 2026-12-19  
**PostgreSQL Engine:** Local disposable `PostgreSQL 18.6` (`initdb.exe` / `pg_ctl.exe` on `127.0.0.1`, ephemeral port, `-A trust`, destroyed immediately after test run)  
**Test Suite:** `tests/phase16/test_live_postgres_rls.py`  
**Command:** `NEXUS_RUN_LOCAL_PG_TESTS=1 .venv\Scripts\python.exe -m pytest tests\phase16\test_live_postgres_rls.py -v`  
**Result:** **2 passed, 0 failed** (17 distinct live PostgreSQL assertions verified; zero production or Supabase connections)

---

## 1. Live PostgreSQL Integration Test Matrix

| # | Test Case | Actual PostgreSQL 18.6 Result | Status |
|---|---|---|---|
| **1** | Normal migration (`PHASE16_RLS_MIGRATION_DRAFT.sql`) + idempotent re-run | Applied cleanly twice with zero errors | **PASS** |
| **2** | Customer A (`CUST-A`) reads own `customers`, `accounts`, `transactions`, `merchants` | Returned `['CUST-A']` and `['M-1']` only | **PASS** |
| **3** | Customer A (`CUST-A`) cannot read Customer B (`CUST-B`) | `0` `CUST-B` rows returned | **PASS** |
| **4** | Customer A cannot read `public.fraud_alerts` | `0` rows returned | **PASS** |
| **5** | Inactive user (`account_status = 'suspended'`) denied across all 5 tables | `0` rows returned (`is_active_user()` = `false`) | **PASS** |
| **6** | Admin (`is_admin()`) reads all 5 tables | Returned all synthetic rows (`2` customers, `2` alerts) | **PASS** |
| **7** | Risk Analyst follows documented table-wide read-only policy | Returned `2` customers, `2` alerts (`SELECT` only) | **PASS** |
| **8** | Business Analyst denied raw `customers`, `accounts`, `transactions`, `fraud_alerts`; allowed `merchants` | `0` rows on 4 financial tables; `1` merchant row | **PASS** |
| **9** | Unassigned user denied across all 5 tables | `0` rows on all 5 tables | **PASS** |
| **10** | Anonymous (`anon`) & `PUBLIC` denied | `InsufficientPrivilege` (`42501`) raised | **PASS** |
| **11** | Unauthorized `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE` as `authenticated` | `InsufficientPrivilege` (`42501`) raised on all 4 DML statements | **PASS** |
| **12** | Rollback (`PHASE16_RLS_ROLLBACK_DRAFT.sql`) without `CASCADE` | Removed all 8 Phase 16 policies; `public.profiles` policies (`2`) intact | **PASS** |
| **13** | Preflight failure: unapproved table-level write grant (`INSERT` on `transactions`) | Aborted with `RaiseException`; zero partial changes | **PASS** |
| **14** | Preflight failure: inherited-role write grant (`temp_writer` → `authenticated`) | Aborted with `RaiseException`; zero partial changes | **PASS** |
| **15** | Preflight failure: column-level write grant (`UPDATE (status)` on `accounts`) | Aborted with `RaiseException`; zero partial changes | **PASS** |
| **16** | Preflight failure: unexpected existing policy on target table | Aborted with `RaiseException`; zero partial changes | **PASS** |
| **17** | Preflight failure: altered definition of expected policy / wrong-table policy name | Aborted with `RaiseException`; zero partial changes | **PASS** |

---

## 2. Migration Decision
- **`PHASE16_RLS_MIGRATION_DRAFT.sql`:** **NO-GO PENDING OWNER APPROVALS** (technical RLS & preflight behavior verified in isolated PostgreSQL 18.6, but owner sign-off is still required on table-wide `risk_analyst` access and live FinSight `table_privileges`/`column_privileges`).
- **Migration `0003`:** **NO-GO**.
