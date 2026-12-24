# Phase 10 — Security and Authentication Design

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Scope:** Production Supabase Auth, `IdentityContext`, `ROLE_AGENT_SCOPE_MATRIX`, SoD, and Threat Controls

---

## 1. Authentication & Identity Pipeline

1. **JWT Verification (`src/identity/jwt_verifier.py`):** Validates `Authorization: Bearer <jwt>` against Supabase JWKS (`ES256`/`RS256`, cached `supabase_jwks_cache_ttl_seconds=300`) or HS256 secret, strictly enforcing `sub`, `exp`, `nbf`, `iss`, and `aud="authenticated"`, and rejecting `alg="none"`.
2. **Canonical Role Resolution (`src/identity/resolver.py`):** Queries `public.profiles` (`id`, `role`, `account_status`) using the caller's JWT (preserving RLS). Inactive (`account_status != 'active'`) and `unassigned` users fail closed (`403`).
3. **Immutable `IdentityContext`:** Constructed server-side; client-supplied `user_id`, `role`, or `authorized_scope` headers/body fields are never trusted (`extra="forbid"` on request models).

---

## 2. Role & Agent Access Matrix (`ROLE_AGENT_SCOPE_MATRIX`)

| Role (`DashboardRole`) | `DataScope` | `NEXUS` | `FINN` | `SHERLOCK` | `ATLAS` | Phase 8 Actions |
|---|---|---|---|---|---|---|
| `admin` | `ADMIN_SCOPE` | Allowed | Allowed | Allowed | Allowed | Propose, Approve (non-self), Execute |
| `risk_analyst` | `RISK_SCOPE` | Allowed | Allowed | Allowed | **Denied** | Risk/Fraud actions (Tier 1/2), peer SoD |
| `business_analyst` | `BUSINESS_SCOPE` | Allowed | Allowed | **Denied** | Allowed | Business report (Tier 1), peer SoD |
| `customer` | `NONE` | **Denied** | **Denied** | **Denied** | **Denied** | **Denied** |
| `unassigned` | `NONE` | **Denied** | **Denied** | **Denied** | **Denied** | **Denied** |

---

## 3. Production Security Controls

- **Permission Changes During Long-Running Tasks & Worker Identity (HIGH-01):**
  - **Zero Raw JWT Persistence:** Raw user JWTs are **never** stored in `agent_system.agent_tasks`, `langgraph_checkpoints`, or Redis. Tasks bind immutable ownership metadata (`owner_user_id`, `owner_role`, `permitted_scope`, `customer_id`, `request_id`) at submission time.
  - **Worker Profile Revalidation Trade-Offs:**
    - *Option A (Recommended for Profile Revalidation):* Narrow, least-privilege PostgreSQL `SECURITY DEFINER` function `agent_system.read_user_profile_status(p_user_id uuid)` returning only `(user_id, role, account_status)` — avoids broad service-role bypass over `public.*` tables.
    - *Option B (Recommended for Scoped Worker Data Reads):* Transaction-scoped PostgreSQL `SET LOCAL role` / `SET LOCAL request.jwt.claims` (populated from verified `owner_user_id` and `owner_role` inside `agent_system` / `public` read transactions) so Supabase RLS policies evaluate against the owning user without storing raw bearer tokens.
    - *Option C (Rejected for Durable Async Tasks):* Storing or forwarding raw user JWTs into DB/Redis — rejected due to token expiry (typically 1h) and credential-exposure risk.
  - **Expired / Revoked / Unavailable Credentials:** If `read_user_profile_status` shows `account_status != 'active'`, role downgrade, or missing profile (or if DB lookup fails), Worker resumption and `/approve` / `/execute` fail closed (`TaskStatus.FAILED` / `403` / `503`).
  - **Requester & Approver Revalidation:** `ControlledActionExecutionEngine.execute_approved_action` revalidates live `public.profiles` status/role for **both** `requester_user_id` and `executor_user_id` (via Option A) alongside `PermissionEngine.authorize_agent`.
- **Cross-Customer Isolation:** `ApprovedToolGateway` + `PermissionEngine` validate `customer_ids ⊆ scoped_customer_ids` and apply `project_and_mask_records` (`****` masking).
- **Prompt Injection & Untrusted Outputs:** `OutputValidator` scans findings, recommendations, limitations, and metric strings; `DeterministicDecisionEngine` never lets LLM text or `requested_action_hint` authorize actions.
- **Tier 3 & Mock-Only Lockout:** All 9 `RestrictedActionCategory` actions remain permanently blocked even with human approval; `is_mock=True` and `ExecutionMode.MOCK_ADAPTER` remain mandatory.
- **Transport, Storage & Admin Access:** TLS 1.2+ in transit, Supabase/Render AES-256 encryption at rest, `sanitize_audit_metadata` redaction in logs, append-only `agent_system.audit_logs`, and MFA-protected Supabase/Render admin access.

---

## 4. Shared FinSight Supabase Isolation Invariants (`ADR-09`)

1. **FinSight `public` Preservation:** Never alter, rename, drop, or recreate existing FinSight `public` tables, RLS policies, or Supabase Auth configuration without separate authorization.
2. **Explicit `agent_system` Qualification:** All NEXUS persistence uses explicitly qualified `agent_system` objects (`psycopg.sql.Identifier(schema)`).
3. **No PostgREST Exposure:** Keep `agent_system` excluded from PostgREST exposed schemas (`pgrst.db_schemas`).
4. **No Unrestricted `public` Access:** Never grant NEXUS runtime roles unrestricted access to `public.*`.
5. **Least-Privilege Split Roles:** Use separate `nexus_api_role` and `nexus_worker_role` with deny-by-default (`REVOKE ALL ... FROM PUBLIC, anon, authenticated`); never run the app as `postgres`.
6. **Zero Client Trust & Zero Raw JWT Storage:** Never trust client-supplied role, `user_id`, `customer_id`, or agent identity; never store raw JWTs in PostgreSQL, Redis, or LangGraph checkpoints.
7. **API-Mediated FinSight Data Access:** Access FinSight financial data through authenticated FinSight APIs (`ApprovedToolGateway` / FinSight HTTP clients), not unrestricted direct DB queries.
