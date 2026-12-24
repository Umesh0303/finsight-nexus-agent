# Phase 16.8 — Read-Only Backend Authorization & Data-Access Audit Report

**Audit Date:** 2026-12-19  
**Mode:** Strictly Read-Only (zero Python, SQL, config, migration, or test files modified).  
**Final Decision:** **NO-GO — Security gaps remain.** *(NEXUS backend RBAC policies and Migration `0003` still allow `risk_analyst` and `business_analyst` access to financial tables that the Phase 16.4/16.8 matrix requires to be **DENIED**, and `IdentityService.resolve_identity()` does not yet populate `IdentityContext.customer_id` from `public.profiles.customer_id`.)*

---

## 1. Detailed Findings Matrix

| # | Area / Endpoint / Function | File & Lines | Table(s) | Auth Mechanism | Role Check & Row Scope | RLS Bypass? | Classification |
|---|---|---|---|---|---|---|---|
| **1** | JWT Verification (`SupabaseJWTVerifier.verify`) | [jwt_verifier.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/identity/jwt_verifier.py#L241-L320) | None | JWKS `ES256`/`RS256` (`iss`, `aud`, `exp`, `nbf`) | Fail-closed cryptographic verification | No | **PASS** |
| **2** | Profile Lookup (`SupabaseProfileStore.get_user_profile`) | [supabase_repo.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/supabase_repo.py#L148-L198) | `public.profiles` | `supabase_anon_key` + verified user JWT (`GET`) | Filters `id=eq.<user_id>`; **does not yet select `customer_id` in line 158** | No | **NEEDS VERIFICATION** |
| **3** | Identity Resolution (`IdentityService.resolve_identity`) | [resolver.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/identity/resolver.py#L120-L191) | `public.profiles` | Verified JWT + profile lookup | Denies inactive, `customer`, `unassigned`. **Gap: omits `customer_id=profile.customer_id` when constructing `IdentityContext` (lines 184–191).** | No | **FAIL** |
| **4** | `ROLE_AGENT_SCOPE_MATRIX` & `DEFAULT_TOOL_POLICIES` (`risk_analyst`) | [policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L17-L22), [policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L80-L170) | `customers`, `accounts`, `transactions`, `fraud_alerts` | `IdentityContext` | **Allows `risk_analyst`** (`RISK_SCOPE`) access to `FINN` and `SHERLOCK` — violates Phase 16.8 matrix (**Deny** all 5 tables). | No | **FAIL** |
| **5** | `ROLE_AGENT_SCOPE_MATRIX` (`business_analyst`) | [policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L23-L28) | `accounts`, `transactions` | `IdentityContext` | **Allows `business_analyst`** (`BUSINESS_SCOPE`) access to `FINN` — violates Phase 16.8 matrix (**Deny** raw financial tables; `merchants` only). | No | **FAIL** |
| **6** | `AuthorizedAgentUserDep` (`/api/v1/agent/tasks`) | [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L42-L50) | Indirect via agents | Bearer JWT + `require_dashboard_roles` | Allows `ADMIN`, `RISK_ANALYST`, `BUSINESS_ANALYST`; denies `CUSTOMER` & `UNASSIGNED`. | No | **FAIL** (allows `risk_analyst` / `business_analyst` to submit tasks hitting financial tools) |
| **7** | Background Task Revalidation (`_execute_task_in_background`) | [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L79-L97) | Indirect | Re-runs `identity_service.resolve_identity` | Aborts on role/status/scope drift before execution. | No | **PASS** |
| **8** | `PostgresReadOnlyToolSource` (`fetch_accounts`, `fetch_transactions`, `fetch_fraud_alerts`) | [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py#L70-L199) | `accounts`, `transactions`, `fraud_alerts` | `is_local=true` GUCs + `SET TRANSACTION READ ONLY` | Denies `customer`, `unassigned`, inactive; **does not yet deny `risk_analyst` or `business_analyst`**. | No (read-only) | **FAIL** |
| **9** | `PostgresReadOnlyToolSource` (ATLAS live analytics) | [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py#L201-L214) | `merchant_metrics` / `customer_segments` (missing) | `IdentityContext` | Raises `UnsupportedLiveAnalyticsError` (`501`), zero synthetic fallback. | No | **PASS** |
| **10** | Migration `0003` (`gw_get_account_balances`, `gw_get_transaction_history`, `gw_get_fraud_alerts`) | [0003_milestone3_readonly_data_gateway.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/migrations/0003_milestone3_readonly_data_gateway.sql#L43-L100) | `accounts`, `transactions`, `fraud_alerts` | `SECURITY INVOKER` + `current_actor_role()` | **Allows `'risk_analyst'` on all 3 functions and `'business_analyst'` on accounts/transactions.** | No (`SECURITY INVOKER`) | **FAIL** |
| **11** | `SupabasePostgRESTRepository.fetch_scoped` | [supabase_repo.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/supabase_repo.py#L41-L145) | Allowlisted 6 `public` tables | `supabase_anon_key` + user JWT (HTTP `GET` only) | Zero `service_role`; enforces `ALLOWED_RESOURCES` and regex column validation. | No | **PASS** |
| **12** | Worker Profile Reader (`agent_system.read_user_profile_status`) | [worker.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/worker.py#L39-L59), [0002_milestone2_runtime_roles_and_rls.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/migrations/0002_milestone2_runtime_roles_and_rls.sql#L95-L106) | `public.profiles` | `SECURITY DEFINER`, `SET search_path = ''`, `REVOKE ALL FROM PUBLIC` | Reads `user_id`, `role`, `account_status` for worker revalidation (migration not yet applied). | Bypasses `profiles` RLS (scoped to 1 UUID by worker only) | **NEEDS VERIFICATION** |
| **13** | Read-Only Financial Data Guarantee | [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py#L142), [postgres_repos.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/postgres_repos.py#L144-L1051) | `public.*` vs `agent_system.*` | `SET TRANSACTION READ ONLY` + HTTP `GET` only | All DML in `postgres_repos.py` targets `agent_system.*` only. | No | **PASS** |

---

## 2. Recommended Corrections (Do Not Implement Until Approved)
1. **Update `src/permissions/policies.py` & `migrations/0003_milestone3_readonly_data_gateway.sql`** to align with the Phase 16.4/16.8 matrix:
   - **Deny `risk_analyst`** on `customers`, `accounts`, `transactions`, `fraud_alerts`, and `merchants` until a verified row-level assignment mechanism exists.
   - **Deny `business_analyst`** on `customers`, `accounts`, `transactions`, and `fraud_alerts` (`merchants` catalog only).
2. **Update `src/data_access/supabase_repo.py:158` & `src/identity/resolver.py:184-191`** so `customer_id` is fetched from `public.profiles` and copied onto `IdentityContext.customer_id`.
3. **Update `src/data_access/live_tool_fetchers.py`** (`_validate_actor_identity`) to reject `risk_analyst` and `business_analyst` on raw financial tools until approved views/assignments exist.
4. **Tests Covering Current vs. Missing:** Existing offline tests pass for the *previous* matrix (where `risk_analyst` and `business_analyst` were allowed `FINN`/`SHERLOCK`); add tests asserting `risk_analyst` is denied all 5 tables, `business_analyst` is denied raw financial tables, and `IdentityContext.customer_id` is populated from `public.profiles`.

---

## 3. Final Decision
- **NO-GO — Security gaps remain.**
