# Phase 16.6B — FinSight Application ACL Dependency Audit Report

**Audit Date:** 2026-12-19  
**Repositories Inspected (Read-Only):**
1. **`NEXUS agent`** (`c:\Users\umesh\my projects\NEXUS agent`): Complete source, migrations, scripts, and tests inspected.
2. **`FinSight AI\fin chatbot`** (`c:\Users\umesh\my projects\FinSight AI\fin chatbot`): FastAPI RAG API, identity service, local RAG store, and Supabase migrations inspected.
3. **`FinSight AI\Dashboards`** (`c:\Users\umesh\my projects\FinSight AI\Dashboards`): Contains **only 6 `.png` dashboard screenshots** (`Admin dashboard.png`, `Business Analyst Dashboard.png`, `customer dashboard.png`, `FinSight AI Dashboard.png`, `login page.png`, `Risk Dashboard.png`); **no frontend source code is present locally**.

**Uninspected External Assets:**
- The deployed **FinSight AI Frontend** (`https://finsight-ai-1054.ai.studio`) source code is **not** present in `c:\Users\umesh\my projects\FinSight AI`.
- Supabase **Queries 2–8** of `PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql` (including `column_privileges`, `pg_policies`, and `information_schema.triggers`) have not yet been supplied.

**Privilege Reconciliation Recommendation:** **NO-GO** *(Cannot safely revoke `anon`/`authenticated` DML, `REFERENCES`, or `TRIGGER` on the 5 FinSight tables until the hosted FinSight AI frontend source code and Supabase Queries 2–8 are audited).*

---

## 1. Table-by-Table Operation Inventory (Inspected Codebases)

### A. `NEXUS agent` Backend
| Target Table | Operation | Source File & Line References | Auth Context | Depends on `anon`/`authenticated` DML? |
|---|---|---|---|---|
| `public.profiles` | `SELECT` (`id`, `role`, `account_status`, optional `customer_id`) | [supabase_repo.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/supabase_repo.py#L153-L198) | `supabase_anon_key` + verified user JWT | **NO** (read-only `GET`) |
| `public.profiles` | `SELECT` via `agent_system.read_user_profile_status(UUID)` | [worker.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/worker.py#L39-L59) | Worker PG connection | **NO** |
| `public.customers` | Allowlisted in `ALLOWED_RESOURCES` (`GET` only) | [supabase_repo.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/supabase_repo.py#L20) | `supabase_anon_key` + verified user JWT | **NO** |
| `public.accounts` | Allowlisted (`GET`); `PostgresReadOnlyToolSource.fetch_accounts` (`SET TRANSACTION READ ONLY`) | [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py#L142-L163) | User JWT / `IdentityContext` | **NO** |
| `public.transactions` | Allowlisted (`GET`); `PostgresReadOnlyToolSource.fetch_transactions` (`SET TRANSACTION READ ONLY`) | [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py#L165-L181) | User JWT / `IdentityContext` | **NO** |
| `public.fraud_alerts` | Allowlisted (`GET`); `PostgresReadOnlyToolSource.fetch_fraud_alerts` (`SET TRANSACTION READ ONLY`) | [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py#L183-L199) | User JWT / `IdentityContext` | **NO** |
| `public.merchants` | Allowlisted in `ALLOWED_RESOURCES` (`GET` only) | [supabase_repo.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/supabase_repo.py#L24) | `supabase_anon_key` + verified user JWT | **NO** |

*(All `INSERT`/`UPDATE` statements in `NEXUS agent` [postgres_repos.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/postgres_repos.py#L144-L1051) target exclusively `agent_system.*` tables.)*

### B. `FinSight AI\fin chatbot` (FinSight RAG API)
| Target Table / RPC | Operation | Source File & Line References | Auth Context | Depends on `anon`/`authenticated` DML? |
|---|---|---|---|---|
| `public.profiles` | `SELECT` (`id,role,account_status,customer_id`) | [identity_service.py](file:///c:/Users/umesh/my%20projects/FinSight%20AI/fin%20chatbot/src/api/services/identity_service.py#L48-L100) | Backend **`SUPABASE_SERVICE_ROLE_KEY`** | **NO** |
| `public.local_rag_documents`, `local_rag_document_sections`, `local_rag_audit_logs`, `local_rag_chunks`, `local_rag_*` RPCs | `SELECT` / `POST /rest/v1/rpc/local_rag_*` | [local_rag_store.py](file:///c:/Users/umesh/my%20projects/FinSight%20AI/fin%20chatbot/src/api/services/local_rag_store.py#L34-L115), [202611260001_local_rag_pgvector_chunks.sql](file:///c:/Users/umesh/my%20projects/FinSight%20AI/fin%20chatbot/supabase/migrations/202611260001_local_rag_pgvector_chunks.sql#L1-L120) | Backend **`SUPABASE_SERVICE_ROLE_KEY`** + `SECURITY DEFINER` RPCs | **NO** (separate `local_rag_*` tables; zero queries against `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`) |
| `POST /api/v1/chat` | Authenticated RAG query | [chat.py](file:///c:/Users/umesh/my%20projects/FinSight%20AI/fin%20chatbot/src/api/routes/chat.py#L19-L59) | Verified user JWT (`get_authenticated_principal`) | **NO** |
| `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants` | **None** in `fin chatbot` | Verified across `src/api/` and `supabase/migrations/` | N/A | **NO** |

### C. `FinSight AI` Hosted Frontend (`https://finsight-ai-1054.ai.studio`)
- **Status:** **UNAUDITED** — `c:\Users\umesh\my projects\FinSight AI\Dashboards` contains only PNG screenshots; the React/TypeScript frontend source code is not stored locally in `FinSight AI`.
- **Risk:** Customer, Admin, Risk, and Business Analyst dashboards in the hosted frontend may issue direct Supabase PostgREST `SELECT`, `INSERT`, `UPDATE`, `UPSERT`, `DELETE`, or `RPC` calls using the `anon` key and authenticated user JWT.

---

## 2. Potentially Affected Features & Unresolved Dependencies
1. **Hosted FinSight AI Frontend Dashboards (`Customer`, `Admin`, `Risk`, `Business Analyst`):**
   - If the frontend reads `customers`, `accounts`, `transactions`, or `fraud_alerts` directly via Supabase JS (`authenticated` + user JWT), enabling Phase 16 RLS will enforce the Phase 16 matrix (notably, `risk_analyst` and `business_analyst` will be denied direct table reads until approved policies/views exist).
   - If the frontend writes directly to any of the 5 tables (e.g., KYC/profile onboarding, fraud alert assignment/status updates, or demo transactions), revoking `authenticated` DML in `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` would break those flows with `42501 permission denied`.
2. **Database Triggers & Functions (Queries 2, 7, 8 Pending):**
   - Any `SECURITY INVOKER` trigger or function on the 5 tables could break if `authenticated` `TRIGGER`/`REFERENCES`/DML privileges are revoked without inspecting Query 7 (`information_schema.triggers`) first.

---

## 3. Final GO / NO-GO Recommendation for Privilege Reconciliation
- **NO-GO** for [PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql) and **NO-GO** for [PHASE16_RLS_MIGRATION_DRAFT.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_RLS_MIGRATION_DRAFT.sql) until:
  1. The hosted FinSight AI frontend source code (`https://finsight-ai-1054.ai.studio`) is audited for all Supabase `.from(...)` and `.rpc(...)` calls.
  2. Queries 2–8 of [PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql) are executed and reviewed.
