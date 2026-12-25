# Phase 29 — ATLAS Secure SQL Patch Report

**Date:** 2026-12-24
**Deliverables:**
- `migrations/0009_phase29_atlas_live_aggregate_gateway.sql`
- `migrations/rollback_0009_phase29_atlas_live_aggregate_gateway.sql`

---

## 1. Migration Design & Compatibility

- **Sequential & Non-Destructive:** `0009` does not rewrite `0001`–`0008`, does not alter `public.*` grants or RLS policies, and does not grant direct `SELECT` on `public.customers` or `public.transactions` to `nexus_api_role` or `nexus_worker_role`.
- **Dependencies:** Requires `0001` (`agent_system` schema) and `0002` (`nexus_api_role`, `nexus_worker_role`, `current_actor_user_id()`, `current_actor_role()`, `current_actor_is_worker()`), all already applied in Supabase.
- **Security Preserved:**
  - `SECURITY DEFINER` with `SET search_path = ''` and explicit schema-qualified identifiers (`agent_system.*`, `public.*`).
  - Zero dynamic SQL.
  - Actor validation (`v_actor_id IS NOT NULL AND v_actor_role IN ('admin', 'business_analyst')`, `ERRCODE = '42501'`).
  - `gw_get_customer_segments`: k-anonymity `>= 5` (`HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size`), minimum 7-day date window (`(p_end_date - p_start_date) >= 6`).
  - Atomic 30/hr per-actor budget (`ERRCODE = '54000'`) and PII-free `md5` audit logging.

---

## 2. Audit & Budget Table Permissions (`atlas_query_budgets`, `atlas_query_audit`)

- `PUBLIC`, `anon`, `authenticated`: **All privileges revoked** (tables and functions).
- `nexus_api_role` / `nexus_worker_role`:
  - **Zero** direct `INSERT`, `UPDATE`, `DELETE`, or `TRUNCATE` on `atlas_query_budgets` or `atlas_query_audit` (only `gw_get_*` mutates them via `SECURITY DEFINER`).
  - `SELECT` on `atlas_query_audit` is gated by `p_atlas_query_audit_admin_select` (`current_actor_is_worker() OR current_actor_role() = 'admin'`).
  - `EXECUTE` only on `gw_get_merchant_analytics` and `gw_get_customer_segments`.

---

## 3. Direct Database Credential Compromise Threat Model

Transaction-local PostgreSQL GUC values (`nexus.actor_user_id`, `nexus.actor_role` set via `set_config(..., true)`) are **not cryptographically protected** against an attacker who holds direct SQL credentials (`nexus_api_login` or `nexus_worker_login`).

If `DATABASE_URL` or `WORKER_DATABASE_URL` is compromised directly:
1. **Actor Spoofing:** A direct SQL caller can run `SELECT set_config('nexus.actor_role', 'admin', true)` and `SELECT set_config('nexus.actor_user_id', '<uuid>', true)`.
2. **Per-Actor Budget Circumvention:** By rotating arbitrary `nexus.actor_user_id` UUIDs in `set_config(...)`, a direct SQL attacker could bypass the 30/hr per-actor budget.
3. **Audit Attribution Manipulation:** `atlas_query_audit.actor_user_id` and `actor_role` would record the attacker-supplied GUC values rather than a verified Supabase JWT identity.
4. **Excessive Aggregate Query Execution:** Repeated calls across rotated UUIDs could execute unlimited aggregate scans on `public.merchants`, `public.customers`, and `public.transactions`.

**Residual Risk & Mitigations:**
- **Bounded Data Exposure:** Even under direct credential compromise, `gw_get_*` never return customer PII, individual accounts, or raw transactions (only k-anonymized `>= 5` cohorts and merchant totals, with zero `public.*` write capability).
- **Operational Mitigations:** Keep `DATABASE_URL` / `WORKER_DATABASE_URL` strictly server-side (Render secret env vars), enforce `database_statement_timeout_ms` (`8000ms`), and monitor `atlas_query_audit` for anomalous UUID diversity or high-frequency calls.

---

## 4. Approval Status

- **Ready for Owner Review & Manual Execution** in Supabase SQL Editor after confirming `public.merchants.merchant_city` and `public.customers.segment` columns exist.
- Live ATLAS Python wiring (`src/data_access/live_tool_fetchers.py`, `src/api/v1/dashboards.py`) remains untouched until `0009` is approved and applied.
