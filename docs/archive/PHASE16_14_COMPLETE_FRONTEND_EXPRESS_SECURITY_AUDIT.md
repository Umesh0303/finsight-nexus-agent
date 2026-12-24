# Phase 16.14 — Complete FinSight Frontend and Express Backend Security Audit

**Audit Date:** 2026-12-19  
**Audit Mode:** Read-only inspection (no source, SQL, Supabase, Render, or Git modifications)  
**Sources Inspected:**
- Exported FinSight AI source (`finsight-ai.zip`, extracted read-only to scratch audit workspace)
- Current NEXUS backend (`src/api/v1/tasks.py`, `src/api/v1/health.py`, `src/api/dependencies.py`, `src/permissions/policies.py`, `src/schemas/tasks.py`)
- Prior reports: [PHASE16_FRONTEND_ACL_DEPENDENCY_REPORT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_FRONTEND_ACL_DEPENDENCY_REPORT.md), [PHASE16_12_FRONTEND_BACKEND_INTEGRATION_AUDIT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_12_FRONTEND_BACKEND_INTEGRATION_AUDIT.md), [PHASE16_13_RISK_ANALYST_TASK_AUTHORIZATION_REMEDIATION_REPORT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_13_RISK_ANALYST_TASK_AUTHORIZATION_REMEDIATION_REPORT.md)

**Final Decision:** **`FAIL`** *(NEXUS frontend client `nexusApi.ts` is well-structured, but the separate Express backend `server.ts` exposes `SUPABASE_SERVICE_ROLE_KEY`-backed `/api/data/*` endpoints that bypass PostgreSQL RLS and violate the approved Phase 16 role matrix; frontend NEXUS role UI also lags Phase 16.10/16.13).*

---

## 1. Source Files Inspected

- **Frontend Auth, Config & Services:** `.env.example`, `vite.config.ts`, `src/App.tsx`, `src/lib/supabase.ts`, `src/services/ragApi.ts`, `src/services/nexusApi.ts`, `src/services/databaseService.ts`, `src/hooks/useNexusTask.ts`, `src/pages/app/NexusAgentPage.tsx`, `src/types/nexus.ts`
- **Express Backend:** `server.ts` (middleware, auth, `/api/data/*` routes, `supabaseAdminClient`)
- **NEXUS FastAPI Backend:** [src/api/v1/tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py), [src/api/v1/health.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/health.py), [src/permissions/policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py)

---

## 2. NEXUS API Contract Compatibility Matrix

| Endpoint | Method | Frontend Caller (`src/services/nexusApi.ts`) | Backend Handler | Contract & Auth Status |
|---|---|---|---|---|
| `/api/v1/health` | `GET` | `checkNexusBackendHealth` (`nexusApi.ts:518-585`) | [health.py:16-24](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/health.py#L16-L24) | **COMPATIBLE** — Public `GET`, `Accept: application/json`, 60s timeout |
| `/api/v1/ready` | `GET` | `checkNexusBackendHealth` (`nexusApi.ts:518-585`) | [health.py:27-39](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/health.py#L27-L39) | **COMPATIBLE** — Public `GET`, reads `status` and `checks` |
| `/api/v1/agent/tasks` | `POST` | `submitNexusTask` (`nexusApi.ts:904-943`) | [tasks.py:261-327](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L261-L327) | **PROTOCOL COMPATIBLE / ROLE UI MISMATCH** — Sends `Authorization: Bearer <jwt>`, omits `role`/`customer_id`, matches `AgentTaskCreateRequest`; however `App.tsx:205-214` & `nexusApi.ts:242-254` still let `RISK_FRAUD_ANALYST` submit, which now returns **HTTP 403** (`dashboard_role_not_permitted`) |
| `/api/v1/agent/tasks/{task_id}` | `GET` | `getNexusTaskStatus` (`nexusApi.ts:949-965`) | [tasks.py:330-348](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L330-L348) | **COMPATIBLE** — JSON polling every `2000ms` via `useNexusTask.ts:34` |
| `/api/v1/agent/tasks/{task_id}/events` | `GET` | `getNexusTaskEvents` (`nexusApi.ts:971-987`) | [tasks.py:417-448](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L417-L448) | **COMPATIBLE** — Polls JSON `AgentTaskEventsResponse` (does not assume SSE) |
| `/api/v1/agent/tasks/{task_id}/result` | `GET` | `getNexusTaskResult` (`nexusApi.ts:993-1009`) | [tasks.py:451-492](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L451-L492) | **COMPATIBLE** — Normalizes `AggregatedTaskResult` & `execution_trace` |
| `/api/v1/agent/tasks/{task_id}/cancel` | `POST` | `cancelNexusTask` (`nexusApi.ts:1015-1031`) | [tasks.py:351-414](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L351-L414) | **COMPATIBLE** — `POST`, handles `200` and terminal `409` |

---

## 3. Frontend Authentication & Credential Findings

1. **Supabase Auth & Token Refresh (PASS):**
   - `src/lib/supabase.ts:3-20` initializes the browser client using only `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY` with `persistSession: true` and `autoRefreshToken: true`.
   - `src/services/ragApi.ts:275-345` (`getVerifiedSupabaseAccessToken`) validates JWT format/expiry and proactively refreshes via `supabase.auth.refreshSession()` within 60 seconds of expiry, failing closed with `UNAUTHENTICATED`.
2. **No Browser `service_role` Exposure (PASS):**
   - Searching all non-server files in `src/` and `vite.config.ts` confirmed zero occurrences of `SUPABASE_SERVICE_ROLE_KEY` or `VITE_SUPABASE_SERVICE_ROLE_KEY`. `.env.example:31-37` keeps `SUPABASE_SERVICE_ROLE_KEY` server-only.
3. **NEXUS Payload Hygiene (PASS):**
   - `submitNexusTask` (`nexusApi.ts:922-933`) explicitly omits `customer_id` and `role`, enforcing `AgentTaskCreateRequest` (`query`, optional `idempotency_key`, sanitized `metadata`).
4. **Legacy Token Read in `databaseService.ts` (MEDIUM):**
   - `src/services/databaseService.ts:30-39` (`getAuthHeader`) still reads `localStorage.getItem('finsight_token')` for Express `/api/data/*` calls instead of `getVerifiedSupabaseAccessToken()`.

---

## 4. Express Backend (`server.ts`) Service-Role Endpoint Inventory

`server.ts:78-79` creates `supabaseAdminClient` with `SUPABASE_SERVICE_ROLE_KEY`, which **bypasses all PostgreSQL RLS**. Although `authenticate` (`server.ts:156-290`) verifies Supabase JWTs via `supabaseServer.auth.getUser(token)`, the endpoints below use `supabaseAdminClient` without enforcing the approved Phase 16 role matrix:

| Express Route | Line Ref | Role Gate in `server.ts` | Tables Accessed via `supabaseAdminClient` | Phase 16 Matrix Compliance |
|---|---|---|---|---|
| `GET /api/data/platform-metrics` | `server.ts:1866-1988` | `authenticate` only (**NO role check**) | `customers`, `accounts`, `transactions`, `fraud_alerts`, `support_cases`, `app_users` | **FAIL** — Allows `customer`, `unassigned`, `risk_analyst`, `business_analyst` |
| `GET /api/data/transactions` | `server.ts:1993-2075` | `customer` scoped to own `customerId`; **no check for `unassigned`, `business_analyst`, `risk_analyst`** | `transactions` | **FAIL** — `business_analyst`, `risk_analyst`, `unassigned` can read all transactions; `customer` self-service active |
| `GET /api/data/customers` | `server.ts:2078-2165` | `customer` scoped to own `customerId`; **no check for `unassigned`, `business_analyst`, `risk_analyst`** | `customers` | **FAIL** — `business_analyst`, `risk_analyst`, `unassigned` can read all customer PII; `customer` self-service active |
| `GET /api/data/accounts` | `server.ts:2167-2229` | `customer` scoped to own `customerId`; **no check for `unassigned`, `business_analyst`, `risk_analyst`** | `accounts` | **FAIL** — `business_analyst`, `risk_analyst`, `unassigned` can read all accounts; `customer` self-service active |
| `GET /api/data/merchants` | `server.ts:2231-2277` | `authenticate` only (**NO role check**) | `merchants` | **FAIL** — `unassigned` and `risk_analyst` not denied |
| `GET /api/data/fraud-alerts` | `server.ts:2280-2340` | Blocks `customer` & `unassigned` only | `fraud_alerts` | **FAIL** — `business_analyst` & `risk_analyst` can read all fraud alerts |
| `PATCH /api/data/fraud-alerts/:id/status` | `server.ts:2354-2389` | Blocks `customer` & `unassigned` only | `fraud_alerts` (`UPDATE`) | **FAIL** — `business_analyst` & `risk_analyst` can mutate `fraud_alerts` via service role |
| `GET /api/data/risk-metrics` | `server.ts:2391-2540` | Blocks `customer` & `unassigned` only | `fraud_alerts`, `transactions` | **FAIL** — `business_analyst` & `risk_analyst` can read all fraud alert summaries |
| `GET /api/data/category-spending` | `server.ts:2708-2755` | `authenticate` only (**NO role check**) | `transactions` | **FAIL** — All roles including `unassigned` & `customer` can trigger `transactions` query |
| `GET /api/data/customer-segments` | `server.ts:2757-2790` | `authenticate` only (**NO role check**) | `customers` | **FAIL** — All roles including `unassigned` & `customer` can trigger `customers` query |
| `GET /api/data/customer-dossier` | `server.ts:2793-2910` | `customer` locked to own ID; **any non-`customer` (including `unassigned`, `business_analyst`, `risk_analyst`) can query `?customerId=...`** | `customers`, `accounts`, `transactions`, `balance_snapshots`, `credit_score_history` | **FAIL** — Critical cross-customer & `unassigned` bypass |
| `GET /api/data/transaction-trends` | `server.ts:2918-2950` | `authenticate` (inspect further if needed) | `transactions` | **FAIL** (unrestricted role access if no role gate) |
| `GET /api/data/analyst-metrics` | `server.ts:2953-3033` | Blocks `customer` & `unassigned` only | `transactions` | **FAIL** — `risk_analyst` not denied |
| `GET /api/data/financial-summary` | `server.ts:3036-3060` | `authenticate` only (**NO role check**) | `transactions` | **FAIL** — No role check; returns static reconciled constants as `isLive: true` |

---

## 5. Security Vulnerabilities & Severity

1. **CRITICAL — Service-Role RLS Bypass Across Express `/api/data/*` Endpoints (`server.ts:1866-3060`):**
   - `supabaseAdminClient` (`SUPABASE_SERVICE_ROLE_KEY`) is used for `transactions`, `customers`, `accounts`, `fraud_alerts`, and `merchants` without enforcing the Phase 16 role matrix. `business_analyst`, `risk_analyst`, and on several routes `unassigned` / `customer` can read raw financial records or `customer-dossier?customerId=...` across customers.
2. **HIGH — Unauthorized Write Operation on `fraud_alerts` (`server.ts:2354-2389`):**
   - `PATCH /api/data/fraud-alerts/:id/status` permits `business_analyst` and `risk_analyst` to update `fraud_alerts` via `supabaseAdminClient` without an approved row-level analyst assignment mechanism.
3. **HIGH — Customer Self-Service Enabled via Service Role (`server.ts:1993-2229, 2793-2910`):**
   - `customer` reads on `customers`, `accounts`, `transactions`, and `customer-dossier` execute via `supabaseAdminClient` rather than user-JWT RLS, while Phase 16 requires customer self-service to remain disabled until RLS ownership isolation is verified.
4. **HIGH — Hardcoded Fallback Aggregates Marked `isLive: true` (`server.ts:1899-1988, 2535+, 2977+, 3036+`):**
   - Multiple Express endpoints return static `RECONCILED_FINANCIAL_TOTALS` / hardcoded arrays with `isLive: true` or without clear non-live flags when live queries are skipped or fail.
5. **MEDIUM — Frontend NEXUS Role UI Lag (`src/App.tsx:205-214`, `src/services/nexusApi.ts:242-254`):**
   - Frontend still grants `RISK_FRAUD_ANALYST` access to `/app/nexus` (which now returns `403` from NEXUS backend) and displays `FINN`/`SHERLOCK` in `getPermittedNexusAgentsForRole` for `RISK_FRAUD_ANALYST` and `FINN` for `BUSINESS_ANALYST`.
6. **MEDIUM — Legacy `localStorage` Token Header (`src/services/databaseService.ts:30-39`):**
   - `databaseService.ts` reads `localStorage.getItem('finsight_token')` instead of `getVerifiedSupabaseAccessToken()`.

---

## 6. Required Remediation

1. **Express Backend (`server.ts`):**
   - Enforce the Phase 16 role matrix on all `/api/data/*` endpoints (deny `unassigned` everywhere; restrict `business_analyst` to `merchants` only; deny `risk_analyst` all 5 tables until row-level assignment exists; disable `customer` self-service on `/api/data/*` until RLS ownership is verified; restrict `PATCH /api/data/fraud-alerts/:id/status` to `admin` only or disable).
   - Migrate read-only user queries from `supabaseAdminClient` (`SUPABASE_SERVICE_ROLE_KEY`) to user-JWT-scoped Supabase clients so PostgreSQL RLS is enforced.
   - Remove static `isLive: true` claims on hardcoded aggregate responses.
2. **Frontend (`src/`):**
   - Update `canRoleAccessNexusWorkspace` and `getPermittedNexusAgentsForRole` in `src/services/nexusApi.ts` and route guard in `src/App.tsx` to align with Phase 16.10/16.13 (`ADMIN` -> all 4 agents; `BUSINESS_ANALYST` -> `NEXUS` + `ATLAS` only; `RISK_FRAUD_ANALYST` -> denied `/app/nexus` until row-level assignment is approved).
   - Replace `localStorage.getItem('finsight_token')` in `src/services/databaseService.ts` with `getVerifiedSupabaseAccessToken()`.

---

## 7. Final Decision

**`FAIL`** — The NEXUS FastAPI integration (`nexusApi.ts`, `useNexusTask.ts`, `ragApi.ts`) is sound at the protocol and JWT layer, but the separate Express backend (`server.ts`) uses `SUPABASE_SERVICE_ROLE_KEY` across `/api/data/*` endpoints without enforcing the approved Phase 16 role matrix, bypassing RLS and exposing unauthorized read/write access to financial tables.
