# PHASE 16.15 — Express Backend Authorization Remediation Plan

**Plan Date:** 2026-12-19  
**Mode:** Read-only planning only (zero source, migration, Supabase, or Render modifications)  
**Sources Inspected:**
- Exported FinSight AI source (`finsight-ai.zip`, extracted to scratch `frontend-audit-source/`: `server.ts`, `src/server/auth.ts`, `src/server/customerFinancialService.ts`, `src/server/geminiChatOrchestrator.ts`, `src/server/ragChatOrchestrator.ts`, `src/server/rag/ragRepository.ts`, `src/server/statements/statementRepository.ts`, `src/App.tsx`, `src/services/nexusApi.ts`, `src/services/databaseService.ts`, `src/hooks/useNexusTask.ts`, `src/pages/app/NexusAgentPage.tsx`, `src/lib/supabase.ts`, `src/services/ragApi.ts`, `.env.example`)
- Required Reports Read: [PHASE16_14_COMPLETE_FRONTEND_EXPRESS_SECURITY_AUDIT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_14_COMPLETE_FRONTEND_EXPRESS_SECURITY_AUDIT.md), [PHASE16_FRONTEND_ACL_DEPENDENCY_REPORT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_FRONTEND_ACL_DEPENDENCY_REPORT.md), [PHASE16_12_FRONTEND_BACKEND_INTEGRATION_AUDIT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_12_FRONTEND_BACKEND_INTEGRATION_AUDIT.md), [PHASE16_13_RISK_ANALYST_TASK_AUTHORIZATION_REMEDIATION_REPORT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_13_RISK_ANALYST_TASK_AUTHORIZATION_REMEDIATION_REPORT.md), [PHASE16_AUTHORIZATION_REMEDIATION_PLAN.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_AUTHORIZATION_REMEDIATION_PLAN.md), [PHASE16_APPLICATION_ACL_DEPENDENCY_REPORT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_APPLICATION_ACL_DEPENDENCY_REPORT.md), [PHASE16_11_REGRESSION_VERIFICATION_REPORT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_11_REGRESSION_VERIFICATION_REPORT.md). (All 7 reports present and read.)

**Final Decision:** **`READY FOR LOCAL IMPLEMENTATION`** *(All critical Express routes, service-role paths, and frontend alignment gaps have been inventoried with exact line references; implementation must proceed in the separate FinSight AI repository following Phases A–F below without modifying remote Supabase or Render).*

---

## 1. Executive Summary

While the NEXUS FastAPI backend enforces the approved Phase 16 authorization matrix (Phases 16.10–16.13), the separate FinSight Express backend (`server.ts`) uses `supabaseAdminClient` (`SUPABASE_SERVICE_ROLE_KEY`, which bypasses all PostgreSQL RLS) across `/api/data/*`, `/api/chat`, and `/api/rag-chat` without enforcing the approved role matrix. Specifically:
- `business_analyst` and `risk_analyst` can read raw `customers`, `accounts`, `transactions`, and `fraud_alerts` via `supabaseAdminClient`.
- `unassigned` and `customer` roles are not blocked on multiple aggregate and table endpoints.
- `PATCH /api/data/fraud-alerts/:id/status` permits `business_analyst` and `risk_analyst` to mutate `fraud_alerts`.
- `customer` self-service remains active via `supabaseAdminClient` on `/api/data/transactions`, `/api/data/customers`, `/api/data/accounts`, and `/api/data/customer-dossier`.
- `authenticate` (`server.ts:207, 248`) defaults unprofiled Supabase users to `'customer'` rather than `'unassigned'`.
- Frontend `src/App.tsx` and `src/services/nexusApi.ts` still route `RISK_FRAUD_ANALYST` to `/app/nexus` (which NEXUS rejects with `403`) and display `FINN` for `BUSINESS_ANALYST` and `RISK_FRAUD_ANALYST`, while `src/services/databaseService.ts` still reads `localStorage.getItem('finsight_token')`.

---

## 2. Complete Express Route Inventory

All routes below are in `server.ts` (unless noted in `src/server/*`). `requireRole` (`server.ts:292`) is currently only applied to `/api/admin/*` (`server.ts:1088-1522`).

| Method | Endpoint | Line Ref | Tables Accessed | Supabase Client | Current Auth / Role Gate | Read / Write | Security Issue | Required Behavior |
|---|---|---|---|---|---|---|---|---|
| `POST` | `/api/auth/register` | `server.ts:331-408` | `profiles` | `supabaseAdminClient` | Public signup | Write (`upsert` `profiles`) | Must ensure role cannot be escalated from body | Force `customer`/`unassigned` server-side; never trust body role |
| `POST` | `/api/auth/mark-verified` | `server.ts:426-457` | `auth.users` | `supabaseAdminClient` | Public / internal | Write (`updateUserById`) | Admin Auth API call | Restrict or verify signed flow |
| `GET` | `/api/admin/users` | `server.ts:1088` | `profiles`, `auth.users` | `supabaseAdminClient` | `authenticate`, `requireRole('admin')` | Read | Compliant (`admin` only) | Preserve `admin`-only |
| `POST` | `/api/admin/users/:id/role` | `server.ts:1131` | `profiles` | `supabaseAdminClient` | `authenticate`, `requireRole('admin')` | Write | Compliant (`admin` only) | Preserve `admin`-only |
| `POST` | `/api/admin/users/:id/status` | `server.ts:1311` | `profiles` | `supabaseAdminClient` | `authenticate`, `requireRole('admin')` | Write | Compliant (`admin` only) | Preserve `admin`-only |
| `DELETE` | `/api/admin/users/:id` | `server.ts:1426` | `profiles`, `auth.users` | `supabaseAdminClient` | `authenticate`, `requireRole('admin')` | Delete | Compliant (`admin` only) | Preserve `admin`-only |
| `GET` | `/api/admin/login-history` | `server.ts:1522` | `login_history` | `supabaseAdminClient` | `authenticate`, `requireRole('admin')` | Read | Compliant (`admin` only) | Preserve `admin`-only |
| `GET` | `/api/data/dashboard-metrics` | `server.ts:1567-1620` | None (static demo strings) | None | `authenticate`; switches on `user.role`, blocks `unassigned` (`403`) | Read | Returns hardcoded `business_analyst`/`risk_analyst`/`customer` metrics | Return `403` for `customer`/`unassigned`/`risk_analyst` data or remove fake live metrics |
| `POST` | `/api/chat` | `server.ts:1639` + `geminiChatOrchestrator.ts:182` + `customerFinancialService.ts:207-648` | `customers`, `accounts`, `merchants`, `transactions` | `supabaseAdmin` | `authenticate` | Read | Uses `supabaseAdmin` for customer financial bundle | Disable `customer` self-service bundle until RLS ownership approved |
| `POST` | `/api/rag-chat` | `server.ts:1688` + `ragChatOrchestrator.ts:322` + `customerFinancialService.ts` | `customers`, `accounts`, `merchants`, `transactions` | `supabaseAdmin` | `authenticate` | Read | Uses `supabaseAdmin` for customer financial bundle | Disable `customer` self-service bundle until RLS ownership approved |
| `GET` | `/api/data/platform-metrics` | `server.ts:1866-1988` | `customers`, `accounts`, `transactions`, `fraud_alerts`, `support_cases`, `app_users` | `supabaseAdminClient` | `authenticate` (**no role check**) | Read | Allows `customer`, `unassigned`, `risk_analyst`, `business_analyst`; static constants marked `isLive: true` | Restrict to `requireRole('admin')`; remove false `isLive: true` on static totals |
| `GET` | `/api/data/transactions` | `server.ts:1993-2075` | `transactions` | `supabaseAdminClient` | `authenticate`; `customer` scoped to own `customerId`; **no check for others** | Read | `business_analyst`, `risk_analyst`, `unassigned` read all transactions; `customer` self-service active | Restrict to `requireRole('admin')`; deny `business_analyst`, `risk_analyst`, `customer`, `unassigned` (`403`) |
| `GET` | `/api/data/customers` | `server.ts:2078-2165` | `customers` | `supabaseAdminClient` | `authenticate`; `customer` scoped to own `customerId`; **no check for others** | Read | `business_analyst`, `risk_analyst`, `unassigned` read all customer PII; `customer` self-service active | Restrict to `requireRole('admin')`; deny all other roles (`403`) |
| `GET` | `/api/data/accounts` | `server.ts:2167-2229` | `accounts` | `supabaseAdminClient` | `authenticate`; `customer` scoped to own `customerId`; **no check for others** | Read | `business_analyst`, `risk_analyst`, `unassigned` read all accounts; `customer` self-service active | Restrict to `requireRole('admin')`; deny all other roles (`403`) |
| `GET` | `/api/data/merchants` | `server.ts:2231-2277` | `merchants` | `supabaseAdminClient` | `authenticate` (**no role check**) | Read | `risk_analyst`, `customer`, `unassigned` not denied | Enforce `requireRole('admin', 'business_analyst')` |
| `GET` | `/api/data/fraud-alerts` | `server.ts:2280-2340` | `fraud_alerts` | `supabaseAdminClient` | `authenticate`; blocks `customer` & `unassigned` | Read | `business_analyst` & `risk_analyst` read all `fraud_alerts` | Restrict to `requireRole('admin')` |
| `PATCH` | `/api/data/fraud-alerts/:id/status` | `server.ts:2354-2389` | `fraud_alerts` | `supabaseAdminClient` | `authenticate`; blocks `customer` & `unassigned` | **Write (`UPDATE`)** | `business_analyst` & `risk_analyst` mutate `fraud_alerts` via service role | **Disable endpoint (`403`/`501`)** or require separate owner approval for `admin`-only |
| `GET` | `/api/data/risk-metrics` | `server.ts:2391-2540` | `fraud_alerts`, `transactions` | `supabaseAdminClient` | `authenticate`; blocks `customer` & `unassigned` | Read | `business_analyst` & `risk_analyst` read all fraud alerts & flagged txns | Restrict to `requireRole('admin')` |
| `GET` | `/api/data/support-cases` | `server.ts:2584-2645` | `support_cases` | `supabaseAdminClient` | `authenticate`; `customer` scoped; **no check for `unassigned`** | Read | `unassigned` can query; `customer` self-service active | Block `unassigned`; enforce explicit role allowlist |
| `POST` | `/api/data/support-cases` | `server.ts:2648-2684` | `support_cases` | `supabaseAdminClient` | `authenticate`; **no role check** | Write (`INSERT`) | `unassigned` can insert; trusts `req.body.customer_id` for non-customers | Block `unassigned`; enforce explicit role allowlist |
| `PATCH` | `/api/data/support-cases/:id/resolve` | `server.ts:2686-2706` | `support_cases` | `supabaseAdminClient` | `authenticate` (**no role check**) | Write (`UPDATE`) | **Any authenticated user (even `customer`/`unassigned`) can resolve any case** | Restrict to `requireRole('admin')` |
| `GET` | `/api/data/category-spending` | `server.ts:2708-2755` | `transactions` | `supabaseAdminClient` | `authenticate` (**no role check**) | Read | `customer`, `unassigned`, `risk_analyst`, `business_analyst` trigger `transactions` query | Restrict to `requireRole('admin')` |
| `GET` | `/api/data/customer-segments` | `server.ts:2757-2790` | `customers` | `supabaseAdminClient` | `authenticate` (**no role check**) | Read | `customer`, `unassigned`, `risk_analyst`, `business_analyst` trigger `customers` query | Restrict to `requireRole('admin')` |
| `GET` | `/api/data/customer-dossier` | `server.ts:2793-2910` | `customers`, `accounts`, `transactions`, `balance_snapshots`, `credit_score_history` | `supabaseAdminClient` | `authenticate`; `customer` locked to own ID; **all other roles query `?customerId=`** | Read | `unassigned`, `business_analyst`, `risk_analyst` query arbitrary customers; `customer` self-service active | Restrict to `requireRole('admin')` |
| `GET` | `/api/data/transaction-trends` | `server.ts:2918-2950` | `transactions` | `supabaseAdminClient` | `authenticate` (**no role check**) | Read | `customer`, `unassigned`, `risk_analyst`, `business_analyst` trigger `transactions` query | Restrict to `requireRole('admin')` |
| `GET` | `/api/data/analyst-metrics` | `server.ts:2953-3033` | `transactions` | `supabaseAdminClient` | `authenticate`; blocks `customer` & `unassigned` | Read | `risk_analyst` & `business_analyst` trigger `transactions` query | Restrict to `requireRole('admin')` |
| `GET` | `/api/data/financial-summary` | `server.ts:3036-3060` | `transactions` | `supabaseAdminClient` | `authenticate` (**no role check**) | Read | All roles trigger `transactions` query; static totals marked `isLive: true` | Restrict to `requireRole('admin')` |

*(Non-financial RAG & statement routes `/api/rag` via `ragRepository.ts` and `/api/statements` via `statementRepository.ts` operate on `rag_documents`/`rag_chunks` and statement tables, not the 5 Phase 16 financial tables, though `/api/rag` and `/api/statements` should also be verified against `admin`/`customer` role gates.)*

---

## 3. Critical and High-Risk Findings

1. **CRITICAL — Service-Role RLS Bypass Across `/api/data/*` (`server.ts:1866-3060`):** `supabaseAdminClient` bypasses PostgreSQL RLS for every caller because routes lack `requireRole(...)`.
2. **CRITICAL — `unassigned` & `customer` Access to Unprotected Aggregates & `customer-dossier` (`server.ts:1866, 2708, 2757, 2793, 2918, 3036`):** Missing role gates allow `unassigned` (and `customer`) to query `transactions` and `customers` or arbitrary `?customerId=`.
3. **CRITICAL — `authenticate` Defaults Unprofiled Users to `'customer'` (`server.ts:207, 248`):** Missing/null `profiles.role` falls back to `'customer'` instead of `'unassigned'`.
4. **HIGH — Unauthorized `fraud_alerts` Mutation (`server.ts:2354-2389`):** `PATCH /api/data/fraud-alerts/:id/status` allows `business_analyst` and `risk_analyst` to mutate `fraud_alerts`.
5. **HIGH — Active `customer` Self-Service via Service Role (`server.ts:1993-2229, 2793-2910` & `customerFinancialService.ts`):** Violates the requirement that customer self-service remain disabled until RLS ownership isolation is separately approved.
6. **HIGH — Hardcoded Fallback Aggregates Marked `isLive: true` (`server.ts:1899-1988, 2535+, 2977+, 3036+`):** Static `RECONCILED_FINANCIAL_TOTALS` and hardcoded arrays are returned as `isLive: true`.
7. **MEDIUM — Frontend Role Routing & Legacy Token (`src/App.tsx:205-214`, `src/services/nexusApi.ts:242-254`, `src/services/databaseService.ts:30-39`):** Frontend exposes `/app/nexus` to `RISK_FRAUD_ANALYST` and `FINN` to `BUSINESS_ANALYST`/`RISK_FRAUD_ANALYST`, and `databaseService.ts` reads `localStorage.getItem('finsight_token')`.

---

## 4. Approved Authorization Matrix (Baseline)

| Role | `customers` | `accounts` | `transactions` | `fraud_alerts` | `merchants` |
|---|---|---|---|---|---|
| `ADMIN` | Approved read | Approved read | Approved read | Approved read | Approved read |
| `BUSINESS_ANALYST` | Denied (`403`) | Denied (`403`) | Denied (`403`) | Denied (`403`) | Approved read |
| `RISK_ANALYST` | Denied (`403`) | Denied (`403`) | Denied (`403`) | Denied (`403`) | Denied (`403`) |
| `CUSTOMER` | Disabled (`403`) | Disabled (`403`) | Disabled (`403`) | Denied (`403`) | Disabled (`403`) |
| `UNASSIGNED` | Denied (`403`) | Denied (`403`) | Denied (`403`) | Denied (`403`) | Denied (`403`) |
| Anonymous | Denied (`401`) | Denied (`401`) | Denied (`401`) | Denied (`401`) | Denied (`401`) |

All financial data access remains **read-only**. Agent permissions (`NEXUS` / `ATLAS` for `BUSINESS_ANALYST`; all 4 agents for `ADMIN`; none for `RISK_ANALYST` / `CUSTOMER` / `UNASSIGNED`) remain separate from raw table permissions.

---

## 5. Exact Remediation Requirements (Express Backend)

1. **Auth Middleware Hardening (`server.ts:156-300`):**
   - Change unprofiled/missing-role default from `'customer'` (`server.ts:207, 248`) to `'unassigned'`.
   - Reject `accountStatus !== 'ACTIVE'` (not only `'suspended'`) fail-closed inside `authenticate` or `requireRole`.
   - Never fall back to client-supplied `role`, `userId`, or `customerId` when authorizing requests.
   - Ensure `requireRole(...allowedRoles)` checks `normalizeRole(user.role)` against an explicit allowlist and returns `403` before any database call.
2. **Route-Level Matrix Enforcement (`server.ts:1866-3060`):**
   - `GET /api/data/merchants`: Add `requireRole('admin', 'business_analyst')`.
   - `GET /api/data/customers`, `/api/data/accounts`, `/api/data/transactions`, `/api/data/fraud-alerts`, `/api/data/risk-metrics`, `/api/data/customer-dossier`, `/api/data/platform-metrics`, `/api/data/category-spending`, `/api/data/customer-segments`, `/api/data/transaction-trends`, `/api/data/analyst-metrics`, `/api/data/financial-summary`: Add `requireRole('admin')`.
   - `PATCH /api/data/support-cases/:id/resolve`: Add `requireRole('admin')`; `GET/POST /api/data/support-cases`: block `unassigned` and enforce explicit role allowlist.
3. **Fraud-Alert Mutation Removal (`server.ts:2354-2389`):**
   - Disable `PATCH /api/data/fraud-alerts/:id/status` (return `403` / `501` read-only enforcement) so neither `risk_analyst` nor `business_analyst` (nor `admin` without separate approval) can mutate `fraud_alerts`. Leave read-only `GET /api/data/fraud-alerts` (`admin` only) intact.
4. **Customer Self-Service Shutdown (`server.ts:1993-2229, 2793-2910` & `customerFinancialService.ts`):**
   - Remove `customer` branches from `/api/data/transactions`, `/api/data/customers`, `/api/data/accounts`, `/api/data/customer-dossier` so `customer` receives `403` (`Self-service financial access is currently disabled`).
   - Disable `fetchAuthorizedCustomerFinancialBundle` for `customer` in `src/server/customerFinancialService.ts` (called by `/api/chat` and `/api/rag-chat`) until a separately reviewed RLS ownership design is approved.
5. **Fallback / Static Telemetry Honesty:**
   - Remove `isLive: true` from static `RECONCILED_FINANCIAL_TOTALS` responses and return explicit `503` or `isLive: false` when live Supabase queries are unavailable.

---

## 6. Frontend Remediation Requirements

1. **`src/services/nexusApi.ts` (`lines 242-254`) & `src/App.tsx` (`lines 205-214`):**
   - Update `canRoleAccessNexusWorkspace(role)` to return `true` only for `ADMIN` and `BUSINESS_ANALYST` (deny `RISK_FRAUD_ANALYST`).
   - Update `/app/nexus` route guard in `src/App.tsx` to deny `RISK_FRAUD_ANALYST` with `<AccessDeniedPage />`.
   - Update `getPermittedNexusAgentsForRole(role)`: `ADMIN` -> `[nexus, finn, sherlock, atlas]`; `BUSINESS_ANALYST` -> `[nexus, atlas]` (remove `finn`); `RISK_FRAUD_ANALYST` -> `[]`.
2. **`src/services/databaseService.ts` (`lines 30-39`):**
   - Replace `localStorage.getItem('finsight_token')` in `getAuthHeader()` with `await getVerifiedSupabaseAccessToken()`.
3. **`src/pages/app/NexusAgentPage.tsx` & Dashboards:**
   - Surface `403` (`dashboard_role_not_permitted`) and `isFallback` / non-live indicators clearly without masking authorization denials with `sampleData.ts` or demo payloads.

---

## 7. Regression Test Strategy

Add automated Express + Frontend tests (using mocked/isolated test harnesses; no remote Supabase execution) verifying:
1. **Anonymous & Invalid/Expired JWT:** Every `/api/data/*` route returns `401` and makes zero `supabaseAdminClient` calls.
2. **Role Matrix per Route & Method:**
   - `unassigned` & `customer`: `403` on all 5 financial table routes (`customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`) and `customer-dossier`, with `0` `supabaseAdminClient` calls.
   - `risk_analyst`: `403` on all 5 financial table routes and `fraud-alerts` `PATCH`, with `0` `supabaseAdminClient` calls.
   - `business_analyst`: `200` on `GET /api/data/merchants`; `403` on `customers`, `accounts`, `transactions`, `fraud-alerts`, `risk-metrics`, `customer-dossier`, and `fraud-alerts` `PATCH`.
   - `admin`: `200` read-only on approved endpoints; `fraud-alerts` `PATCH` denied (`403`/`501`).
3. **Fail-Closed Auth:** Unprofiled Supabase user defaults to `unassigned` (`403`); inactive/suspended account returns `403`.
4. **Frontend & NEXUS Compatibility:** `RISK_FRAUD_ANALYST` blocked from `/app/nexus`; `BUSINESS_ANALYST` sees `NEXUS` + `ATLAS` only; `databaseService.ts` uses `getVerifiedSupabaseAccessToken()`; NEXUS `403` for `RISK_ANALYST` handled cleanly.

---

## 8. Implementation Sequencing

- **Phase A — Express Auth & Role Middleware:** Default unprofiled users to `'unassigned'`, enforce `ACTIVE` status, harden `requireRole`.
- **Phase B — Route-Level Authorization Enforcement:** Apply `requireRole('admin')` / `requireRole('admin', 'business_analyst')` across all `/api/data/*` routes.
- **Phase C — Fraud-Alert Mutation Removal:** Disable `PATCH /api/data/fraud-alerts/:id/status`.
- **Phase D — Customer Self-Service Shutdown:** Remove `customer` access from `/api/data/*` and `customerFinancialService.ts` (`/api/chat`, `/api/rag-chat`).
- **Phase E — Frontend Role & Legacy-Token Alignment:** Update `src/App.tsx`, `src/services/nexusApi.ts`, `src/services/databaseService.ts`, and error handling.
- **Phase F — Regression Tests & Full Verification:** Execute Express, frontend, and NEXUS integration regression suites.

*(Dependencies requiring separate owner approval before any future re-enablement: (1) row-level analyst assignment mechanism for `risk_analyst`, (2) verified `customer` RLS ownership path for self-service, and (3) `admin` write-action approval if `fraud_alerts` status updates are ever re-enabled.)*

---

## 9. Risks and Dependencies

- **UI Impact on Existing Dashboards:** Enforcing `403` on `/api/data/*` for `risk_analyst`, `business_analyst` (non-merchants), and `customer` will cause existing FinSight Risk, Business Analyst, and Customer dashboard views to show access-denied/empty states until approved aggregate views or RLS-backed self-service are separately designed and approved.
- **Separate Repositories:** Express and frontend changes must be applied in the FinSight AI repository (`finsight-ai.zip` upstream), not in `NEXUS agent`.

---

## 10. Explicit GO / NO-GO & Final Decision

- **GO / NO-GO:** **GO** for local implementation of Phases A–F in the FinSight AI repository; **NO-GO** for any remote Supabase migration, RLS change, or Render deployment until Phases A–F are implemented and verified by regression tests.
- **Final Decision:** **`READY FOR LOCAL IMPLEMENTATION`**
