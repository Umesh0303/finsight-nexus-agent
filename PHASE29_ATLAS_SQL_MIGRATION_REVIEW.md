# Phase 29 — ATLAS SQL Migration Review

**Proposed Migration:** `migrations/0009_phase29_atlas_live_aggregate_gateway.sql`
**Rollback Script:** `migrations/rollback_0009_phase29_atlas_live_aggregate_gateway.sql`
**Verification Script:** `phase29_atlas_verify.sql`

---

## 1. Migration History & Dependency Summary

| Sequence | Migration File | Status on Live Supabase | Notes |
| :--- | :--- | :--- | :--- |
| `0001` | `0001_milestone1_agent_system_core.sql` | Applied | `agent_system` schema & 9 core tables |
| `0002` | `0002_milestone2_runtime_roles_and_rls.sql` | Applied | `nexus_*` roles, `current_actor_*()` helpers, `FORCE RLS` |
| `0003` | `0003_milestone3_readonly_data_gateway.sql` | Draft (Not applied) | `FINN`/`SHERLOCK` `SECURITY INVOKER` wrappers |
| `0004` | `0004_phase18_2_public_function_hardening.sql` | Draft (Not applied) | `public` function hardening |
| `0005` | `0005_phase18_2_atlas_and_public_rls.sql` | Draft (Not applied) | Superseded for ATLAS by `0009` (no `public.*` policy coupling) |
| `0006` | `0006_phase18_agent_tasks_customer_id_text.sql` | Applied | `agent_tasks.customer_id` -> `TEXT` |
| `0007` | `0007_phase19_agent_cases_and_dashboards.sql` | Applied | Phase 19 cases & dashboards tables |
| `0008` | `0008_phase20_risk_analyst_agent_tasks_rls.sql` | Applied | `risk_analyst` `agent_tasks` RLS |
| **`0009`** | **`0009_phase29_atlas_live_aggregate_gateway.sql`** | **Proposed** | **Self-contained ATLAS aggregate gateway (`gw_get_*`, budgets, audit)** |

`0009` includes an explicit fail-safe preflight checking `agent_system`, `current_actor_user_id()`, `current_actor_role()`, `current_actor_is_worker()`, `public.merchants`, `public.customers`, `public.transactions`, `nexus_api_role`, and `nexus_worker_role` before modifying any objects.

---

## 2. SQL Design & Privilege Summary

- **Functions:** `agent_system.gw_get_merchant_analytics` & `agent_system.gw_get_customer_segments` (`SECURITY DEFINER`, `VOLATILE`, `SET search_path = ''`, zero dynamic SQL).
- **Authorization:** `v_actor_id IS NOT NULL AND v_actor_role IN ('admin', 'business_analyst')` (`42501`).
- **Data Protection:** k-anonymity `>= 5`, minimum 7-day date window (`>= 6` days), 30 queries/actor/hour atomic budget (`54000`), PII-free `md5` audit logging.
- **Least-Privilege Grants:**
  - `PUBLIC`, `anon`, `authenticated`: all privileges revoked on tables and functions.
  - `nexus_api_role`, `nexus_worker_role`: `EXECUTE` on `gw_get_*`, `SELECT`-only on `atlas_query_audit` (gated by `current_actor_is_worker() OR current_actor_role() = 'admin'`), zero direct DML on `atlas_query_budgets`/`atlas_query_audit`, zero new `SELECT` grants on `public.*`.

---

## 3. Security Risks & Threat Model (Direct Credential Compromise)

Transaction-local PostgreSQL GUC values (`nexus.actor_user_id`, `nexus.actor_role` set via `set_config(..., true)`) are **not cryptographically protected** against a caller who possesses direct SQL credentials (`nexus_api_login` or `nexus_worker_login`). Under direct credential compromise:
- **Actor Spoofing / Audit Manipulation:** A direct SQL session can run `set_config('nexus.actor_role', 'admin', true)` and supply arbitrary `nexus.actor_user_id` values.
- **Budget Circumvention & Excessive Queries:** Rotating arbitrary `nexus.actor_user_id` UUIDs bypasses the 30/hr per-actor budget.
- **Residual Risk & Mitigations:** Blast radius is bounded to non-PII, k-anonymized (`>= 5`) aggregates with zero `public.*` writes; keep `DATABASE_URL`/`WORKER_DATABASE_URL` server-side only, enforce `statement_timeout` (`8000ms`), and monitor `atlas_query_audit`.

---

## 4. Explicit Staging Review Recommendation

**`GO FOR STAGING EXECUTION`** (pending operator execution of `PHASE29_PRE_EXECUTION_CHECKLIST.md` in Supabase SQL Editor and verification via `phase29_atlas_verify.sql`).
