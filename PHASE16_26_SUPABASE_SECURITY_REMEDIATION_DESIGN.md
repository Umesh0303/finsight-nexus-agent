# PHASE 16.26 — Supabase Security Remediation Design (Based on Live Queries 1–8)

**Design Date:** 2026-12-20  
**Mode:** Strictly Read-Only Design & Documentation (zero SQL executed, zero remote DB changes, zero edits to existing `.sql` files, zero deployments or commits)  
**GO / NO-GO for Preparing Corrected Migration SQL:** **`GO`** *(Ready to author/update local SQL migration drafts; remote execution remains **`NO-GO`** until the prepared SQL is reviewed and tested in an isolated PostgreSQL instance).*

---

## 1. Live Supabase Evidence Summary (Queries 1–8)
- **Query 1 & 2 (Table & Column Privileges):** `anon`, `authenticated`, and `service_role` hold broad `INSERT`, `REFERENCES`, `SELECT`, and `UPDATE` table/column privileges on `accounts`, `customers`, `fraud_alerts`, `merchants`, and `transactions`; `profiles` has separate grants; `postgres` holds owner privileges.
- **Query 3 (Schema Privileges):** `anon`, `authenticated`, `service_role` have `USAGE` (not `CREATE`) on `public`; `postgres` has `USAGE` + `CREATE`.
- **Query 4 & 5 (RLS State & Policies):** RLS is enabled (not forced) on all 6 audited `public` tables (`postgres` owns all 6). `public.profiles` has 4 policies using `is_admin()`, `auth.uid()`, and `is_active_user()`; the 5 financial tables have **zero** policies (default-deny for `authenticated`/`anon` under RLS, though excessive grants still exist).
- **Query 6 (Roles):** `anon`, `authenticated`, `service_role`, `postgres` exist; `nexus_api_role` and `nexus_worker_role` do not exist; `service_role` and `postgres` bypass RLS; no role is superuser.
- **Query 7 (Functions):** 29 `public` functions reviewed; `PUBLIC` `EXECUTE` exists on `current_authenticated_customer_id()`, `handle_rag_document_updated_at()`, and `normalize_canonical_customer_id(text)`; local RAG functions are restricted to `service_role` and `postgres`.
- **Query 8 (Triggers):** 13 enabled user-defined triggers protect local RAG writes, audit logs, profile integrity, and login history.

---

## 2. Section A — Resolve Migration Conflicts (`0002`)
Remove `'risk_analyst'` from all 4 `agent_system` RLS policies in [migrations/0002_milestone2_runtime_roles_and_rls.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/migrations/0002_milestone2_runtime_roles_and_rls.sql):
- `p_agent_tasks_select` (`line 153`): change `IN ('risk_analyst', 'business_analyst')` -> `= 'business_analyst'`.
- `p_agent_tasks_insert` (`line 161`): change `IN ('admin', 'risk_analyst', 'business_analyst')` -> `IN ('admin', 'business_analyst')`.
- `p_agent_tasks_update` (`line 173`): change `IN ('risk_analyst', 'business_analyst')` -> `= 'business_analyst'`.
- `p_action_proposals_all` (`line 214`): change `IN ('risk_analyst', 'business_analyst')` -> `= 'business_analyst'`.

---

## 3. Section B — API and Worker Database Identities (`NOLOGIN` + `SET ROLE`)
- `0002:11-15` defines `nexus_api_role` and `nexus_worker_role` as `NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`, while `PostgresDatabase` ([src/data_access/db.py:51-82](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/db.py#L51-L82)) uses a single `settings.database_url`.
- **Recommended Least-Privilege Pattern (Single Login + `SET LOCAL ROLE`):**
  1. Create one dedicated non-superuser, `NOBYPASSRLS`, `NOINHERIT` connection role (e.g., `nexus_runtime_login` with `LOGIN`), granted membership in `nexus_api_role` and `nexus_worker_role` (without `INHERIT`, so it holds zero `agent_system` or `public` privileges until `SET LOCAL ROLE` is executed!).
  2. In `PostgresDatabase.unit_of_work(is_worker=...)` ([src/data_access/db.py:130-165](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/db.py#L130-L165)), execute `SET LOCAL ROLE nexus_worker_role` (when `is_worker=True`) or `SET LOCAL ROLE nexus_api_role` (when `is_worker=False`) transaction-locally alongside `nexus.actor_*` settings — Supavisor transaction-pooler safe and avoids needing two separate `database_url` secrets.
  3. **Authentication Separation:** API authenticates callers via Supabase JWT + `public.profiles`; Worker authenticates tasks via `agent_system.read_user_profile_status(UUID)` (`0002:94-110`).

---

## 4. Section C — Financial Data Access Design (Phase 16 Matrix)
1. **Privilege Reconciliation (`public` 5 financial tables):** Revoke table-level AND column-level (`Query 2`) `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, `TRIGGER` from `anon` and `authenticated`, and `SELECT` from `anon`, preserving all 13 triggers (`Query 8`) and `public.profiles` / RAG protections.
2. **RLS Policies (`authenticated` + `nexus_api_role` / `nexus_worker_role`):**
   - `ADMIN`: Read-only `SELECT` on all 5 tables (`is_admin()` for `authenticated`; `agent_system.current_actor_role() = 'admin'` for `nexus_*_role` via `0003` `SECURITY INVOKER` `gw_*` functions).
   - `BUSINESS_ANALYST`: `SELECT` on `public.merchants` only (denied `customers`, `accounts`, `transactions`, `fraud_alerts`).
   - `RISK_ANALYST`, `CUSTOMER`, `UNASSIGNED`, `anon`: Zero `SELECT` policies on all 5 tables (default-deny).
   - **No financial writes** permitted for any application role.

---

## 5. Section D — ATLAS Aggregate Gateway Design ([contracts.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/atlas/contracts.py) vs `0003`)
Design two `SECURITY DEFINER` (or `SECURITY INVOKER` over aggregate views), `STABLE`, `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO nexus_api_role, nexus_worker_role` functions in a future `0004` / updated `0003`:
1. **`agent_system.gw_get_merchant_analytics(p_category TEXT, p_merchant_city TEXT, p_start_date DATE, p_end_date DATE, p_limit INT)`:**
   - **Input Validation:** Clamp `p_limit` to `1..200` (default `50`), validate `p_start_date <= p_end_date`.
   - **Role & Read-Only Gate:** Require `agent_system.current_actor_role() IN ('admin', 'business_analyst')` and `SET TRANSACTION READ ONLY` in [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py).
   - **Output:** `(merchant_id TEXT, merchant_name TEXT, category TEXT, total_volume NUMERIC, tx_count BIGINT)` aggregating `public.merchants` + `public.transactions` (zero PII).
2. **`agent_system.gw_get_customer_segments(p_segment_name TEXT, p_start_date DATE, p_end_date DATE, p_min_cohort_size INT)`:**
   - **K-Anonymity & Input Validation:** Enforce `GREATEST(COALESCE(p_min_cohort_size, 5), 5)` and `HAVING COUNT(DISTINCT c.customer_id) >= GREATEST(COALESCE(p_min_cohort_size, 5), 5)`.
   - **Role Gate:** Require `agent_system.current_actor_role() IN ('admin', 'business_analyst')`.
   - **Output:** `(segment_name TEXT, customer_count BIGINT, avg_spend NUMERIC)` (zero `customer_id` or PII).
   - **Auditability:** Invoked exclusively through `ApprovedToolGateway` (`data_access_requested` / `data_access_approved` audit events).

---

## 6. Section E — `SECURITY DEFINER` & `PUBLIC EXECUTE` Review (Query 7)
1. **`handle_rag_document_updated_at()`:** Trigger function (`UPDATE` timestamp). Triggers execute in table-trigger context and do **not** require `PUBLIC` `EXECUTE`; safe to revoke `PUBLIC` `EXECUTE` (retain `postgres`/`service_role` if needed).
2. **`normalize_canonical_customer_id(text)`:** Pure string normalizer; if used by `authenticated` RLS/views or triggers, grant `EXECUTE` only to `authenticated` (or `nexus_api_role`) rather than `PUBLIC` (and `anon` does not need it).
3. **`current_authenticated_customer_id()`:** Evaluates `auth.uid()` -> `profiles.customer_id`; should be restricted to `authenticated` only (revoke `PUBLIC` and `anon` `EXECUTE`).
*(Note: Do NOT revoke any of these until verified against Query 4 `profiles` policy definitions and Query 8 trigger dependencies.)*

---

## 7. Section F — Migration Sequence, Verification & Rollback Plan
1. **Sequence:**
   1. Update local drafts: `0002` (remove `'risk_analyst'`, add `nexus_runtime_login` + `SET LOCAL ROLE`), `0003` (add `SELECT`+RLS for `nexus_*_role` on `public` tables + `ATLAS` `gw_*` functions), and `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` (table + column revokes).
   2. Test full sequence (`0001` -> `0002` -> `PHASE16_PRE_MIGRATION` -> `PHASE16_RLS` -> `0003`) in disposable PostgreSQL 18.6 (`tests/phase16/test_live_postgres_rls.py` + worker/ATLAS tests).
   3. Execute remotely only after explicit owner approval.
2. **Rollback Safety:** [scripts/db/rollback_agent_system.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/scripts/db/rollback_agent_system.sql) (`DROP SCHEMA agent_system RESTRICT`) and [scripts/db/rollback_nexus_roles.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/scripts/db/rollback_nexus_roles.sql) drop only NEXUS-owned objects without `CASCADE`, preserving all `public` RAG, `profiles`, and auth objects.

---

## 8. Unresolved Risks & GO / NO-GO
- **Unresolved Risks:**
  1. Legacy FinSight Express backend (`server.ts`) on Google AI Studio still uses `SUPABASE_SERVICE_ROLE_KEY` in production until synced with Phases 16.16–16.19.
  2. Revoking `handle_rag_document_updated_at()` `PUBLIC` `EXECUTE` must be tested alongside local RAG document updates to confirm zero trigger breakage.
- **Recommendation:** **`GO`** for preparing the corrected local SQL migration drafts; **`NO-GO`** for remote execution until the prepared SQL is reviewed and verified in disposable PostgreSQL.
