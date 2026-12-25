# Phase 29.1 — Independent SQL Security & Staging Readiness Audit

**Date:** 2026-12-24
**Auditor Role:** Senior PostgreSQL Security Engineer / Backend Security Auditor
**Scope:** Independent review of `migrations/0009_phase29_atlas_live_aggregate_gateway.sql`, `rollback_0009`, `phase29_atlas_verify.sql`, and `tests/phase29/test_phase29_atlas_migration_invariants.py`.

---

## 1. Final Decision

**`CONDITIONALLY READY — STAGING EXECUTION REQUIRED`**

Static SQL security, least-privilege grants, `SECURITY DEFINER` hardening, and rollback safety are verified locally. Live/staging execution against PostgreSQL is still required to confirm runtime behavior, `public.*` column compatibility, and RLS enforcement under `nexus_api_login` / `nexus_worker_login`.

---

## 2. Independent Findings by Severity

| ID | Severity | Finding | Status |
| :--- | :--- | :--- | :--- |
| **F-1** | **LOW** | **One-sided date filter bypasses 7-day window in `gw_get_customer_segments`:** Passing `p_start_date = CURRENT_DATE` with `p_end_date = NULL` (or vice versa) bypassed `(p_end_date - p_start_date) < 6`. | **Remediated** in `0009` (`IF (p_start_date IS NULL) <> (p_end_date IS NULL)`). |
| **F-2** | **MEDIUM** | **Static invariant test coverage gaps:** `test_phase29_atlas_migration_invariants.py` previously checked only substring presence of `SECURITY DEFINER` once and did not assert function `REVOKE`/`GRANT EXECUTE`, `ON CONFLICT` budget atomicity, or `CASCADE`-free rollback. | **Remediated** in `tests/phase29/test_phase29_atlas_migration_invariants.py`. |
| **F-3** | **LOW** | **Unbounded growth of `atlas_query_budgets` & `atlas_query_audit`:** Runtime roles have no `DELETE`; 1 row per `(actor_user_id, hour)` and 1 audit row per call accumulate until periodic owner retention cleanup. | **Documented** (operational maintenance). |
| **F-4** | **INFORMATIONAL** | **Direct DB credential compromise threat boundary:** Transaction-local GUCs (`nexus.actor_user_id`, `nexus.actor_role` via `set_config(..., true)`) are **not cryptographically protected** against a caller holding direct SQL credentials (`nexus_api_login`/`nexus_worker_login`). | **Documented** (blast radius bounded to non-PII, k-anonymized `>= 5` aggregates). |

---

## 3. SQL-Level & Architecture Verification

- **Sequencing (`0009`):** `0001`, `0002`, `0006`, `0007`, `0008` are applied; `0003`–`0005` are unapplied drafts. `0009` is self-contained, depends only on `0001` + `0002` + `public.{merchants,customers,transactions}`, and enforces a fail-safe preflight (`DO $$ ... $$`) before creating any objects.
- **`SECURITY DEFINER` (`gw_get_merchant_analytics`, `gw_get_customer_segments`):** Both lock `SET search_path = ''`, schema-qualify all objects, use zero dynamic SQL, revoke `PUBLIC`/`anon`/`authenticated`, and grant `EXECUTE` exclusively to `nexus_api_role` and `nexus_worker_role`. Zero `public.*` `SELECT` grants are added.
- **RLS & Audit/Budget Security:** Both `atlas_query_budgets` and `atlas_query_audit` have `ENABLE` + `FORCE ROW LEVEL SECURITY` and `PUBLIC`/`anon`/`authenticated` revoked. Runtime roles have zero direct DML; only `admin`/`worker` context can `SELECT` from `atlas_query_audit`.
- **Query Budget & Aggregate Privacy:** Atomic `INSERT ... ON CONFLICT (actor_user_id, window_bucket) DO UPDATE` enforces `<= 30` queries/actor/hour (`54000`); rolled-back failures do not consume budget. `gw_get_customer_segments` enforces `min_cohort_size >= 5`, `HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size`, and paired `>= 7`-day date windows.
- **Rollback Safety:** `rollback_0009` drops only the 2 functions and 2 tables without `CASCADE`.
