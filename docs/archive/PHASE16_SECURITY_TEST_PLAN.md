# Phase 16.4 — Security Test Plan (Offline/Static vs. Isolated PostgreSQL 18)

**Important Distinction:**
- **Offline / Static-SQL Tests (`tests/phase16/test_phase16_rls_and_agent_contracts.py`):** Verify local NEXUS RBAC, FINN/SHERLOCK/ATLAS contracts, static invariants of `PHASE16_RLS_MIGRATION_DRAFT.sql` / `PHASE16_RLS_ROLLBACK_DRAFT.sql`, and that `PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql` is strictly `SELECT`-only.
- **Isolated PostgreSQL 18 Integration Tests (`tests/phase16/test_live_postgres_rls.py`):** Execute real SQL against a disposable local PostgreSQL 18.6 cluster (`NEXUS_RUN_LOCAL_PG_TESTS=1`), verifying all 20 scenarios below.
- **Real FinSight Supabase Audit (`PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql`):** Pending owner execution in Supabase SQL Editor.

---

## 20 Isolated PostgreSQL 18 Integration Scenarios

1. Customer A cannot read Customer B's records (`customers`, `accounts`, `transactions`).
2. Customer A can read permitted Customer A records.
3. Inactive customers (`suspended`) are denied across all 5 tables.
4. Admin (`is_admin()`) access follows the approved policy on all 5 tables.
5. **Risk Analyst is denied on all four financial tables (`customers`, `accounts`, `transactions`, `fraud_alerts`) and `merchants`.**
6. Business Analyst is denied on all four financial tables.
7. Approved `merchants` access works only for `admin`, `business_analyst`, and `customer`.
8. Unassigned users are denied across all 5 tables.
9. Anonymous (`anon`) users are denied (`42501 permission denied`).
10. Unauthorized `INSERT`, `UPDATE`, `DELETE`, and `TRUNCATE` fail (`42501 permission denied`).
11. Unsafe table-level write privileges abort migration (`RAISE EXCEPTION`).
12. Unsafe column-level write/reference privileges abort migration (`RAISE EXCEPTION`).
13. Inherited write privileges abort migration (`RAISE EXCEPTION`).
14. Unexpected policies abort migration (`RAISE EXCEPTION`).
15. Incorrect expected policy definitions abort migration (`RAISE EXCEPTION`).
16. Policy names attached to incorrect tables abort migration (`RAISE EXCEPTION`).
17. Failed migration leaves no partial changes (transactional rollback).
18. Rollback removes only the 8 Phase 16 policies without `CASCADE`.
19. Existing `public.profiles` policies remain intact.
20. Idempotent migration re-run succeeds cleanly.
