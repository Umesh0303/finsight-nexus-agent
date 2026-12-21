# Phase 16.9 — Backend Authorization Remediation Plan

**Plan Date:** 2026-12-19  
**Source Audit:** [PHASE16_BACKEND_AUTHORIZATION_AUDIT_REPORT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_BACKEND_AUTHORIZATION_AUDIT_REPORT.md)  
**Mode:** Planning Only (zero Python, SQL, migration, test, or config files modified).  
**Final Status:** **READY FOR IMPLEMENTATION** *(Local NEXUS backend code & Migration `0003` draft alignment can be implemented safely; remote Supabase deployment remains blocked on Queries 2–8 and FinSight frontend audit).*

---

## 1. Finding-by-Finding Remediation Plan

### Area 1 — Risk Analyst Authorization (Audit Findings #4, #6, #8, #10)
- **Current State (FAIL):** `risk_analyst` is currently permitted access to `FINN` and `SHERLOCK` (`customers`, `accounts`, `transactions`, `fraud_alerts`) in:
  - [policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L17-L22) (`ROLE_AGENT_SCOPE_MATRIX[DashboardRole.RISK_ANALYST]`)
  - [policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L80-L170) (`DEFAULT_TOOL_POLICIES` `RISK_SCOPE` entries)
  - [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L42-L50) (`AuthorizedAgentUserDep`)
  - [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py#L70-L85) (`_validate_actor_identity`)
  - [0003_milestone3_readonly_data_gateway.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/migrations/0003_milestone3_readonly_data_gateway.sql#L43-L100) (`gw_get_account_balances`, `gw_get_transaction_history`, `gw_get_fraud_alerts`)
- **Proposed Changes:**
  1. Empty `ROLE_AGENT_SCOPE_MATRIX[DashboardRole.RISK_ANALYST]` to `{}` (or deny raw financial tools while preserving `SherlockAgent` class/architecture untouched).
  2. Remove `DataScope.RISK_SCOPE` from `DEFAULT_TOOL_POLICIES` for `get_customer_financial_profile`, `get_account_balances`, `get_transaction_history`, and `get_fraud_alerts`.
  3. Add `DashboardRole.RISK_ANALYST` to the deny set in `_validate_actor_identity` in `src/data_access/live_tool_fetchers.py` and remove `'risk_analyst'` from all 3 `gw_*` functions in `migrations/0003_milestone3_readonly_data_gateway.sql`.
  4. Do **not** invent an analyst-assignment table or assume `assigned_analyst_id` maps to `auth.uid()`.
- **Security Rationale:** Enforces the owner's Phase 16.4 decision denying table-wide `risk_analyst` access until a verified row-level assignment mechanism exists.

### Area 2 — Business Analyst Authorization (Audit Findings #5, #6, #8, #10)
- **Current State (FAIL):** `business_analyst` is allowed `FINN` (`BUSINESS_SCOPE`) in [policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L23-L28) and `gw_get_account_balances` / `gw_get_transaction_history` in [0003_milestone3_readonly_data_gateway.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/migrations/0003_milestone3_readonly_data_gateway.sql#L43-L74).
- **Proposed Changes:**
  1. Remove `AgentName.FINN` from `ROLE_AGENT_SCOPE_MATRIX[DashboardRole.BUSINESS_ANALYST]` so `business_analyst` cannot access raw `accounts` or `transactions`.
  2. Preserve `AtlasAgent` architecture; keep live `get_merchant_analytics` / `get_customer_segmentation` returning `501 UnsupportedLiveAnalyticsError` until approved aggregate contracts exist.
  3. Remove `'business_analyst'` from `gw_get_account_balances` and `gw_get_transaction_history` in `migrations/0003_milestone3_readonly_data_gateway.sql`.
  4. Restrict `business_analyst` database access exclusively to the approved `public.merchants` non-PII catalog.

### Area 3 — Customer Identity Mapping (Audit Findings #2, #3)
- **Current State (FAIL / NEEDS VERIFICATION):**
  - [supabase_repo.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/supabase_repo.py#L158) selects only `("id", "role", "account_status")`, omitting `customer_id`.
  - [resolver.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/identity/resolver.py#L184-L191) builds `IdentityContext(...)` without `customer_id=profile.customer_id`.
- **Proposed Changes:**
  1. Update `SupabaseProfileStore.get_user_profile()` (`src/data_access/supabase_repo.py:158`) to select `("id", "role", "account_status", "customer_id")`.
  2. Pass `customer_id=profile.customer_id` into `IdentityContext(...)` in `IdentityService.resolve_identity()` (`src/identity/resolver.py:184-191`).
  3. Never accept `customer_id` from client headers, query params, or request bodies as an authorization source.
  4. Fail closed if a `customer`-role profile has `customer_id IS NULL` or blank.

### Area 4 — Customer Row-Level Isolation (Audit Finding #3 & `customer` Self-Service Gap)
- **Current State:** `IdentityService.resolve_identity()` (`src/identity/resolver.py:155-167`) currently denies `DashboardRole.CUSTOMER` (`role_customer_denied`).
- **Proposed Design (Option A PostgREST):**
  - If customer self-service read access is enabled in a future phase, forward the verified user JWT via `SupabasePostgRESTRepository.fetch_scoped(...)` against `customers`, `accounts`, `transactions` (and `merchants`), filtering by `customer_id=eq.<identity.customer_id>` **in addition to** PostgreSQL RLS (`auth.uid() -> profiles.id -> profiles.customer_id`).
  - Explicitly deny `fraud_alerts` for `customer` at both API/RBAC and RLS layers.
  - Keep `customer` denied in `IdentityService` until the customer-owned read path and tests are approved and enabled.

### Area 5 — Migration `0003` & Compatibility (Audit Findings #10, #12)
- Update `migrations/0003_milestone3_readonly_data_gateway.sql` to restrict `gw_get_account_balances`, `gw_get_transaction_history`, and `gw_get_fraud_alerts` strictly to `agent_system.current_actor_role() = 'admin'` (removing `'risk_analyst'` and `'business_analyst'`).
- Preserve `public.profiles` policies, triggers, and helper functions (`is_admin()`, `is_active_user()`) completely untouched.
- Keep all Phase 16.5 preflight checks (`REFERENCES`, `TRIGGER`, column-level grants, `pg_auth_members`, normalized `pg_policies.qual`) intact.
- Keep `agent_system.read_user_profile_status` (`0002`) marked pending M2 live verification.
- No change to `PHASE16_RLS_ROLLBACK_DRAFT.sql` or `scripts/db/rollback_agent_system.sql` (neither uses `CASCADE`).

---

## 2. Implementation Sequence
1. **Step 1:** Update `src/data_access/supabase_repo.py` (`customer_id` in profile `SELECT`) and `src/identity/resolver.py` (`customer_id=profile.customer_id` on `IdentityContext`).
2. **Step 2:** Update `src/permissions/policies.py` (`ROLE_AGENT_SCOPE_MATRIX` and `DEFAULT_TOOL_POLICIES`) to remove `risk_analyst` and `business_analyst` raw financial access while keeping `admin` allowed.
3. **Step 3:** Update `src/data_access/live_tool_fetchers.py` (`_validate_actor_identity`) and `migrations/0003_milestone3_readonly_data_gateway.sql` to match the Phase 16.8 matrix (`admin`-only on raw financial `gw_*` functions).
4. **Step 4:** Update/add automated tests covering the 10 scenarios below (updating older Phase 8–15 tests that asserted the superseded `risk_analyst`/`business_analyst` matrix).
5. **Step 5:** Re-run `pytest -q`, isolated PG 18.6 tests, `ruff`, `mypy`, `compileall`, and `git diff --check`.

---

## 3. Required Automated Tests
1. `risk_analyst` denied all five target tables (`customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`).
2. `business_analyst` denied `customers`, `accounts`, `transactions`, and `fraud_alerts`.
3. `business_analyst` permitted `merchants` catalog only.
4. `customer` (when self-service enabled) accesses only verified own `customer_id` records.
5. Cross-customer access (`CUST-A` → `CUST-B`) denied.
6. Missing `profiles.customer_id` fails closed for customer-scoped access.
7. `unassigned` users denied everywhere.
8. `admin` retains explicitly approved read-only access.
9. All financial DML (`INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, `TRIGGER`) remains denied.
10. Existing agent task submission, polling, cancellation, and result authorization remain intact.

---

## 4. Rollback Considerations, Risks & Unresolved Questions
- **Rollback:** Local code changes are cleanly reversible via Git; SQL drafts remain unexecuted and `CASCADE`-free.
- **Compatibility Risk:** Updating `ROLE_AGENT_SCOPE_MATRIX` will intentionally break older Phase 8/11 tests that expected `risk_analyst` to run `SHERLOCK`/`FINN` and `business_analyst` to run `FINN`—those tests must be updated alongside the policy change.
- **Unresolved External Questions:**
  1. Hosted FinSight AI frontend (`https://finsight-ai-1054.ai.studio`) Supabase access remains unaudited (source not present locally).
  2. Live Supabase Queries 2–8 (`column_privileges`, `pg_auth_members`, `pg_class`, `pg_policies`, `triggers`, `pg_proc`) remain pending.

---

## 5. Final Status
- **READY FOR IMPLEMENTATION** *(Local backend & Migration `0003` draft alignment only; live Supabase deployment remains **NO-GO** until Queries 2–8 and frontend audit complete).*
