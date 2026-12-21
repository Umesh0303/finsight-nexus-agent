# NEXUS Phase 16.12 — FinSight Frontend and Backend Integration Security Audit

**Audit Date:** 2026-12-19  
**Audit Mode:** Read-only inspection (no source, SQL, Supabase, Render, or Git modifications)  
**Backend State:** NEXUS repository after Phase 16.10 & Phase 16.11 (`530 passed, 5 skipped`, `ruff`, `mypy`, `compileall`, `git diff --check` passing)  
**Frontend Source Reference:** Exported FinSight AI frontend source ZIP (**NOT FOUND LOCALLY**)  
**Final Decision:** **`INCOMPLETE`**

---

## 1. Frontend Source Availability (Blocker for Full Verification)

A read-only search of the active workspace (`c:\Users\umesh\my projects\NEXUS agent`) and sibling directory (`c:\Users\umesh\my projects\FinSight AI`) confirmed that the **previously exported FinSight AI frontend source ZIP is not present locally**:

- `c:\Users\umesh\my projects\NEXUS agent` contains only the Python/FastAPI NEXUS backend (`src/`, `tests/`, `migrations/`, `docs/`).
- `c:\Users\umesh\my projects\FinSight AI` contains `Dashboards/` (6 `.png` screenshots only), `Data/`, and `fin chatbot/` (FinSight RAG backend), with no exported React/TypeScript frontend source ZIP or extracted directory.
- This matches the prior Phase 16.7 finding in [PHASE16_FRONTEND_ACL_DEPENDENCY_REPORT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_FRONTEND_ACL_DEPENDENCY_REPORT.md).

**Result:** All **backend** contracts, authentication, RBAC, and data-integrity controls below are verified directly from source; all **frontend** file/line references, API callers, token-refresh behavior, and UI fallback checks remain **UNAUDITED** until the exported FinSight AI frontend source ZIP is placed in the workspace.

---

## 2. Endpoint Compatibility Matrix (Backend Verified / Frontend Unaudited)

All NEXUS v1 routes are mounted under `/api/v1` in [src/api/v1/router.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/router.py#L7-L11) and configured in [src/main.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/main.py#L89-L103).

| Endpoint | Method | Backend Source & Line Ref | Auth / Role Gate | Request Schema | Response Schema & Status Codes | Frontend Caller Status |
|---|---|---|---|---|---|---|
| `/api/v1/health` | `GET` | [health.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/health.py#L16-L24) | Public (no bearer token) | None | `200` `HealthResponse` (`status="ok"`, `service`, `version`, `environment`) | **UNAUDITED** |
| `/api/v1/ready` | `GET` | [health.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/health.py#L27-L39) | Public (no bearer token) | None | `200` `ReadinessResponse` (`status="ready"`, `checks`) | **UNAUDITED** |
| `/api/v1/agent/tasks` | `POST` | [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L261-L327) | `AuthorizedAgentUserDep` (`ADMIN`, `RISK_ANALYST`, `BUSINESS_ANALYST`; `CUSTOMER`/`UNASSIGNED` -> `403`) | `AgentTaskCreateRequest` (`extra="forbid"`, `query`, optional `customer_id`, `idempotency_key`, bounded `metadata`) | `202` `AgentTaskSubmissionResponse` (`request_id`, `status`, `created_at`, `status_url`, `events_url`, `result_url`); `401`, `403`, `409`, `422` | **UNAUDITED** |
| `/api/v1/agent/tasks/{task_id}` | `GET` | [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L330-L348) | `AuthorizedAgentUserDep` + `_ensure_task_access` (owner/role/scope or `ADMIN`) | Path `task_id: UUID` | `200` `AgentTaskStatusResponse` (`request_id`, `status`, `selected_agents`, `result`, `limitations`, `error`, `created_at`, `updated_at`); `401`, `403`, `404` | **UNAUDITED** |
| `/api/v1/agent/tasks/{task_id}/events` | `GET` | [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L417-L448) | `AuthorizedAgentUserDep` + `_ensure_task_access` | Path `task_id: UUID` | `200` `AgentTaskEventsResponse` (`request_id`, `status`, `events`, `created_at`, `updated_at`); `401`, `403`, `404` | **UNAUDITED** |
| `/api/v1/agent/tasks/{task_id}/result` | `GET` | [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L451-L492) | `AuthorizedAgentUserDep` + `_ensure_task_access` | Path `task_id: UUID` | `200` `AggregatedTaskResult`; `409` (`task_in_progress` or `task_result_unavailable`); `401`, `403`, `404` | **UNAUDITED** |
| `/api/v1/agent/tasks/{task_id}/cancel` | `POST` | [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L351-L414) | `AuthorizedAgentUserDep` + `_ensure_task_access` | Path `task_id: UUID` | `200` `AgentTaskStatusResponse` (idempotent if already `cancelled`); `409` (`task_already_finished`); `401`, `403`, `404` | **UNAUDITED** |

### CORS & HTTP Header Compatibility (Backend)
- `CORSMiddleware` in [src/main.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/main.py#L89-L95) allows `GET`, `POST`, `OPTIONS`, headers `Authorization`, `Content-Type`, `X-Correlation-ID`, `allow_credentials` from [src/config/settings.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/config/settings.py#L38-L41), and rejects wildcard `*` with credentials in [src/config/settings.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/config/settings.py#L119-L120).

---

## 3. Role Compatibility Matrix

| Role | Backend Agent Permissions (`ROLE_AGENT_SCOPE_MATRIX`) | Backend Table Scope (Phase 16.10) | `/api/v1/agent/tasks*` HTTP Behavior | Expected Frontend Impact |
|---|---|---|---|---|
| `admin` | `NEXUS`, `FINN`, `SHERLOCK`, `ATLAS` ([policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L11-L16)) | Approved read-only access across all 5 tables | `202` submit, full polling/events/result/cancel | Compatible, pending frontend inspection |
| `risk_analyst` | `{}` — all 4 agents denied ([policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L17-L20)) | Denied all 5 tables (`customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`) | `POST` returns `202`, then background revalidation/orchestration fails/rejects with `selected_agents=[]` (see Finding F-1) | **Likely UI break/degradation** on Risk Dashboard if it expects `SHERLOCK`/`FINN` findings; **UNAUDITED** in frontend code |
| `business_analyst` | `NEXUS`, `ATLAS` only; `FINN` & `SHERLOCK` denied ([policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L21-L26)) | `merchants` catalog / aggregate analytics only; raw `customers`, `accounts`, `transactions`, `fraud_alerts` denied ([policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L145-L180)) | `202` submit; `ATLAS` runs, `FINN`/`SHERLOCK` denied with `limitations` | **Likely UI break** if Business Analyst screen expects `FINN` financial metrics; **UNAUDITED** in frontend code |
| `customer` | `{}` — all 4 agents denied ([policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L27)) | Self-service disabled; all 5 tables denied | Immediate `403` (`dashboard_role_not_permitted`) at [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L40-L49) | Customer self-service must remain disabled in UI; **UNAUDITED** in frontend code |
| `unassigned` | `{}` — all 4 agents denied ([policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L28)) | Denied all 5 tables | Immediate `403` (`dashboard_role_not_permitted`) at [tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L40-L49) | Must show access-denied / pending-assignment state; **UNAUDITED** |

---

## 4. Authentication & Data-Flow Findings (Backend Verified)

1. **JWT Verification & Server-Side Identity Resolution (PASS — Backend):**
   - `get_bearer_token` ([dependencies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/dependencies.py#L204-L221)) extracts the bearer token and fails closed with `401` (`missing_bearer_token`).
   - `IdentityService.resolve_identity` ([resolver.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/identity/resolver.py#L40-L139)) verifies JWT signature/issuer/audience/expiry via `SupabaseJWTVerifier`, then looks up `public.profiles` using the **user's own JWT** (`user_jwt=token`, preserving RLS, no `service_role`), validates `profile.user_id == claims.user_id`, active `account_status`, and canonical `DashboardRole`.
2. **Untrusted Client Metadata & Customer IDs (PASS — Backend):**
   - `AgentTaskCreateRequest` ([tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/schemas/tasks.py#L109-L141)) uses `extra="forbid"`, explicitly documents that user identity/role are never accepted from the body, and treats `metadata` as non-authoritative.
   - Non-admin execution enforces server-resolved `IdentityContext.customer_id` from `public.profiles.customer_id` rather than trusting client-supplied `customer_id`.
3. **Background Task Revalidation (PASS — Backend):**
   - `_execute_task_in_background` ([tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L75-L120)) re-verifies the user's JWT and profile before executing `orchestrator.run_task` and marks the task `REJECTED` if the role, scope, or active status changed.
4. **Structured Error Handling (PASS — Backend):**
   - `register_exception_handlers` ([exceptions.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/exceptions.py#L81-L120)) returns sanitized `ErrorResponse` JSON (`error_code`, `message`, `details`, `correlation_id`) for `401`, `403`, `404`, `422`, `409`, and `500` without leaking secrets or stack traces.
5. **Finding F-1 — Risk Analyst Upfront `202` vs Deferred Failure (Integration Risk):**
   - `AuthorizedAgentUserDep` ([tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L40-L49)) still includes `DashboardRole.RISK_ANALYST`, so `POST /api/v1/agent/tasks` returns `202 Accepted` for a Risk Analyst even though `ROLE_AGENT_SCOPE_MATRIX[RISK_ANALYST]` denies all agents. The frontend must either handle `status="failed"`/`"rejected"` on polling or `AuthorizedAgentUserDep` should be reviewed if upfront `403` is desired.
6. **Frontend Auth, Token Refresh & Synthetic-Data Integrity (UNAUDITED):**
   - Cannot verify whether the frontend acquires/refreshes tokens solely via `getVerifiedSupabaseAccessToken()`, exposes no `service_role` key, avoids trusting client-side role claims, or avoids falling back to synthetic/mock financial data when backend endpoints return `403`/`409`/`500` without the exported frontend source ZIP.

---

## 5. Recommended Integration Tests

Once the exported frontend source is available (and in backend-to-frontend staging integration tests):

1. **Role & Authorization Matrix:**
   - Valid `admin` `POST /api/v1/agent/tasks`, polling `GET /{task_id}`, `GET /{task_id}/events`, `GET /{task_id}/result`, and `POST /{task_id}/cancel`.
   - `risk_analyst` denied raw financial tables (`customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`) and denied `FINN`/`SHERLOCK`/`NEXUS`/`ATLAS`.
   - `business_analyst` denied raw financial tables & `FINN`/`SHERLOCK`; permitted `ATLAS` merchant catalog / aggregate queries only.
   - `customer` and `unassigned` receive `403` on `/api/v1/agent/tasks*` (self-service disabled).
2. **JWT & Error Handling:**
   - Missing JWT (`401`), expired/tampered JWT (`401`), role/scope denied (`403`), cross-user task `GET`/`events`/`result`/`cancel` (`404`), malformed payload/extra fields (`422`), in-progress `/result` or finished `/cancel` (`409`), and `500`/`501` error-boundary handling in the UI.
3. **Data Integrity & Lifecycle:**
   - Verify `contains_mock_data` / `is_mock` flags are surfaced honestly and no UI fallback substitutes synthetic data on `403`/`500`.

---

## 6. Required Next Actions & Final Decision

1. **Provide Frontend Source:** Place the exported FinSight AI frontend source ZIP (or extracted folder) inside the workspace (e.g. `c:\Users\umesh\my projects\NEXUS agent\finsight_frontend_export\`) so Phase 16.7 and Phase 16.12 frontend inspections can be completed with exact file and line references.
2. **Review Finding F-1:** Confirm whether `DashboardRole.RISK_ANALYST` should remain in `AuthorizedAgentUserDep` (returning `202` followed by task failure) or return upfront `403` until row-level analyst assignment is implemented.

**Final Decision:** **`INCOMPLETE`** *(Backend contracts, auth, RBAC, and error handling are verified; frontend source ZIP was not present locally, so frontend API integration, token refresh, role screens, and UI fallback checks could not be audited).*
