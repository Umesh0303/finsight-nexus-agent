# Phase 29.2 — ATLAS Staging Security Test Plan

## 1. Static / Offline Tests (Executed Locally — No DB Required)
- `tests/phase29/test_phase29_atlas_migration_invariants.py::test_migration_0009_security_and_dependency_invariants`:
  - Verifies `BEGIN`/`COMMIT`, dependency preflight, `SECURITY DEFINER` (x2), `SET search_path = ''` (x2), zero dynamic `EXECUTE`, `min_cohort_size < 5`, paired date check, `7`-day window, atomic `ON CONFLICT` budget (`> 30`), `md5` audit, `FORCE ROW LEVEL SECURITY`, `PUBLIC`/`anon`/`authenticated` revokes, narrow `EXECUTE` grants, zero `public.*` `SELECT` grants, and `CASCADE`-free rollback.

## 2. Live Staging PostgreSQL Tests (Require Dedicated Staging DB)

### A. Authorized Cases
- `admin` (`nexus_api_login` + `set_config('nexus.actor_role', 'admin', true)`): executes `gw_get_merchant_analytics` & `gw_get_customer_segments` successfully.
- `business_analyst`: executes both functions successfully; cannot `SELECT` from `public.customers` or `public.transactions` directly.
- Worker (`nexus_worker_login` + `is_worker=true`): `EXECUTE` permitted when actor context is valid.

### B. Unauthorized Cases
- `customer`, `risk_analyst`, `unassigned`, and missing actor context (`NULL`): rejected with `ERRCODE = '42501'`.
- `anon` and `authenticated` roles: rejected with `permission denied for function`.
- API pool (`role="api"`) attempting `is_worker=True`: rejected with `PermissionError` in `PostgresDatabase.unit_of_work`.

### C. Input Validation
- `start_date > end_date`: rejected.
- `start_date` only (`end_date IS NULL`) or `end_date` only (`start_date IS NULL`): rejected.
- `end_date - start_date < 6` (`< 7` days): rejected.
- `p_min_cohort_size < 5` or `> 1000`: rejected.
- `p_limit < 1` or `> 200`: rejected.

### D. Operational Behavior
- Atomic 30-query-per-actor-per-hour budget: 31st call raises `ERRCODE = '54000'`.
- Concurrent calls do not race past `30`.
- `atlas_query_audit` records `md5` fingerprint (zero PII); runtime roles cannot `INSERT`/`UPDATE`/`DELETE`.
- Transaction rollback clears `nexus.actor_*` and does not consume budget.
