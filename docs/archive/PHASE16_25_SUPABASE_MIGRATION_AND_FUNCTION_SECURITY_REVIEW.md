# PHASE 16.25 — Supabase Migration and Function Security Review

**Audit Date:** 2026-12-20  
**Mode:** Strictly Read-Only Audit (no SQL executed, no remote Supabase connections, no migrations/roles/grants modified, no commits/pushes)  
**Final Recommendation:** **`NO-GO FOR DIRECT EXECUTION`** *(All 8 read-only Supabase audit queries have now been executed and reviewed; remote execution of current drafts remains blocked until `0002` `risk_analyst` policy conflicts, `nexus_api_role`/`nexus_worker_role` `public`-table `SELECT`+RLS grants, `NOLOGIN` connection/SET ROLE design, `PUBLIC` `EXECUTE` functions, and `ATLAS` aggregate SQL contracts are resolved in prepared SQL).*

---

## 1. Existing Migration Inventory

| Artifact | Location | Scope & Status |
|---|---|---|
| **M1 Core Schema** | [migrations/0001_milestone1_agent_system_core.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/migrations/0001_milestone1_agent_system_core.sql) | Creates `agent_system` schema, `fencing_token_seq`, and 9 core tables (`agent_tasks`, `task_execution_states`, `task_outbox`, `action_proposals`, `approval_requests`, `approval_decisions`, `action_executions`, `verification_records`, `audit_logs`); **local draft, not applied**. |
| **M2 Runtime Roles & RLS** | [migrations/0002_milestone2_runtime_roles_and_rls.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/migrations/0002_milestone2_runtime_roles_and_rls.sql) | Creates `nexus_api_role` & `nexus_worker_role` (`NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`), revokes `PUBLIC`/`anon`/`authenticated`, adds `current_actor_*()` helpers, `read_user_profile_status(UUID)`, and `FORCE ROW LEVEL SECURITY` policies; **local draft, not applied**. |
| **M3 Read-Only Data Gateway** | [migrations/0003_milestone3_readonly_data_gateway.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/migrations/0003_milestone3_readonly_data_gateway.sql) | Creates `SECURITY INVOKER` functions `gw_get_account_balances`, `gw_get_transaction_history`, `gw_get_fraud_alerts` (`admin`-only); **explicitly marked `NO-GO / DRAFT`**. |
| **Phase 16 Pre-Migration & RLS Drafts** | [PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql), [PHASE16_RLS_MIGRATION_DRAFT.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_RLS_MIGRATION_DRAFT.sql) | Revokes `anon`/`authenticated` DML/`REFERENCES`/`TRIGGER` and enables `authenticated` RLS on the 5 `public` financial tables; **Queries 1–8 confirm broad `anon`/`authenticated` table & column privileges and zero policies on the 5 tables**. |
| **FinSight RAG Migrations** | `FinSight AI\fin chatbot\supabase\migrations\202611260001_local_rag_pgvector_chunks.sql` | Additive `public.local_rag_*` tables, `local_rag_guard_direct_writes()` trigger, and `SECURITY DEFINER` `local_rag_*` RPCs; **isolated from the 5 financial tables**. |
| **Rollback Scripts** | [scripts/db/rollback_agent_system.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/scripts/db/rollback_agent_system.sql), [scripts/db/rollback_nexus_roles.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/scripts/db/rollback_nexus_roles.sql) | Explicit reverse-dependency drops using `RESTRICT` (no `CASCADE`). |

---

## 2. Migration Dependency Analysis
- **Ordering:** `0001` (schema/tables) -> `0002` (roles, `agent_system` RLS, `read_user_profile_status`) -> Phase 16 Queries 2–8 & ACL/RLS reconciliation on the 5 `public` tables -> `0003` (`SECURITY INVOKER` `gw_*` functions + `SELECT`/RLS grants for `nexus_api_role`/`nexus_worker_role`) -> future `ATLAS` aggregate gateway functions.
- **Missing Dependencies:**
  1. `0003` functions use `SECURITY INVOKER` (`0003:37, 66, 95`), so `nexus_api_role` and `nexus_worker_role` require explicit `SELECT` grants and RLS policies on `public.accounts`, `public.transactions`, and `public.fraud_alerts` (not yet granted in `0002`, `0003`, or `PHASE16_RLS_MIGRATION_DRAFT.sql`).
  2. `0002` creates `nexus_api_role` and `nexus_worker_role` as `NOLOGIN` (`0002:11-15`), while `PostgresDatabase` ([src/data_access/db.py:51-82](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/db.py#L51-L82)) connects via a single `settings.database_url`; distinct `LOGIN` roles (or role-switching) must be aligned before production.

---

## 3. Function Implementation & Permission Review
- **`agent_system.read_user_profile_status(UUID)` (`0002:94-110`):** `SECURITY DEFINER`, `STABLE`, `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO nexus_api_role, nexus_worker_role`. Safe, minimal projection (`id, role, account_status`).
- **`agent_system.gw_get_account_balances`, `gw_get_transaction_history`, `gw_get_fraud_alerts` (`0003:25-112`):** `SECURITY INVOKER`, `STABLE`, `SET search_path = ''`, `WHERE agent_system.current_actor_role() = 'admin'`, `LIMIT 100`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO nexus_api_role, nexus_worker_role`. Aligned with verified FinSight columns (omits nonexistent `balance`).
- **RAG Functions (`202611260001_local_rag_pgvector_chunks.sql:29-115`):** `SECURITY DEFINER` with `SET search_path = pg_catalog, public, extensions, pg_temp`, write-guard trigger, and `local_rag_assert_active_admin`. Preserved untouched.

---

## 4. Conflicts with the Phase 16 Role Matrix & Live Query 1–8 Evidence
1. **Stale `'risk_analyst'` in `0002` RLS Policies (`0002:153, 161, 173, 214`):** `p_agent_tasks_select`, `p_agent_tasks_insert`, `p_agent_tasks_update`, and `p_action_proposals_all` still include `'risk_analyst'`, conflicting with Phase 16.13 where `RISK_ANALYST` is denied NEXUS task creation/access.
2. **Live Query 1 & 2 (Table & Column Privileges):** `anon`, `authenticated`, and `service_role` hold broad `INSERT`, `REFERENCES`, `SELECT`, and `UPDATE` table and column privileges on `accounts`, `customers`, `fraud_alerts`, `merchants`, and `transactions`.
3. **Live Query 4 & 5 (RLS State):** RLS is enabled (not forced) on all 6 audited `public` tables (`postgres` owns all 6); `profiles` has 4 policies using `is_admin()`, `auth.uid()`, and `is_active_user()`, while the 5 financial tables have **zero** RLS policies.
4. **Live Query 6, 7 & 8 (Roles, Functions & Triggers):** `nexus_api_role` and `nexus_worker_role` do not exist yet; `service_role` and `postgres` have `BYPASSRLS` (none is superuser); 3 of 29 `public` functions have `PUBLIC` `EXECUTE` (`current_authenticated_customer_id()`, `handle_rag_document_updated_at()`, `normalize_canonical_customer_id(text)`); 13 enabled triggers protect RAG writes, audit, profile integrity, and login history.

---

## 5. ATLAS Database Integration Gaps
- Phase 18.1 defined typed Pydantic contracts in [src/agents/atlas/contracts.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/atlas/contracts.py) (`MerchantMetricsQuery`, `MerchantMetricRow`, `CustomerSegmentsQuery`, `CustomerSegmentRow`).
- `0003` does **not** yet include `gw_get_merchant_analytics` or `gw_get_customer_segments`, and `public.merchant_metrics` / `public.customer_segments` do not exist. When later added, they must be `READ ONLY`, aggregate-only, `k`-anonymized (`customer_count >= 5`), and accessible to `admin` and `business_analyst`.

---

## 6. Proposed API & Worker Permission Architecture
- **API (`nexus_api_role`):** `USAGE` on `agent_system`; `SELECT, INSERT, UPDATE` on `agent_tasks` / `task_execution_states` / `task_outbox` / `approval_requests`; `SELECT, INSERT` on `audit_logs` / `action_proposals` / `approval_decisions` / `action_executions` / `verification_records`; `EXECUTE` on `read_user_profile_status` and `gw_*` (when `enable_live_agent_data=True`).
- **Worker (`nexus_worker_role`):** Same `agent_system` grants + `EXECUTE` on `read_user_profile_status` and `gw_*` (`SET TRANSACTION READ ONLY` enforced in [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py)). Neither role gets `BYPASSRLS`, `SUPERUSER`, or any DML on `public.*`.

---

## 7. Recommended Remediation Sequence & Rollback Considerations
1. Review live Queries 1–8 findings via [PHASE16_26_SUPABASE_SECURITY_REMEDIATION_DESIGN.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_26_SUPABASE_SECURITY_REMEDIATION_DESIGN.md).
2. Remove `'risk_analyst'` from `0002` `agent_system.agent_tasks` and `agent_system.action_proposals` RLS policies.
3. Reconcile `anon`/`authenticated` table & column DML/`REFERENCES`/`TRIGGER` privileges on the 5 `public` tables while preserving the 13 triggers and `public.profiles` / RAG protections.
4. Apply `0001` -> `0002` -> `0003` (with `SELECT` + `admin` RLS policies for `nexus_api_role`/`nexus_worker_role` and `SET ROLE` / connection-identity design) and `ATLAS` aggregate SQL functions matching `src/agents/atlas/contracts.py`.
- **Rollback:** [rollback_agent_system.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/scripts/db/rollback_agent_system.sql) and [rollback_nexus_roles.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/scripts/db/rollback_nexus_roles.sql) safely drop `agent_system` (`RESTRICT`) and `nexus_*` roles without `CASCADE` or touching `public.*`.

---

## 8. Final Recommendation
**`NO-GO FOR DIRECT EXECUTION`** — Queries 1–8 are now complete, but existing migration SQL drafts must first be updated per [PHASE16_26_SUPABASE_SECURITY_REMEDIATION_DESIGN.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_26_SUPABASE_SECURITY_REMEDIATION_DESIGN.md) and verified in an isolated PostgreSQL instance before any remote execution.
