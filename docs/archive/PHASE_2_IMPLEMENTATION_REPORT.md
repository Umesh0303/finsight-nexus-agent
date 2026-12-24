# FinSight AI Multi-Agent System — Phase 2 Implementation Report

**Phase:** Phase 2 — Authentication, Identity, Permission Control & Secure Data Access  
**Status:** Complete (Awaiting Phase 3 Approval)

---

## 1. Summary of Implemented Components

1. **Supabase JWT Authentication (`src/identity/jwt_verifier.py`):**
   - Cryptographic verification via `PyJWT` supporting both asymmetric JWKS (`ES256`, `RS256` with TTL key caching) and symmetric `HS256` (`SUPABASE_JWT_SECRET`).
   - Enforces algorithm allowlist (explicitly rejecting `alg="none"`), `exp`, `nbf`, `iss`, `aud`, and UUID `sub` validation.
2. **Trusted Identity Resolution (`src/identity/resolver.py`, `src/identity/models.py`):**
   - Resolves canonical `role` and `account_status` from `public.profiles` via `ProfileStore`.
   - Rejects missing profiles, inactive accounts (`disabled`, `suspended`, etc.), `unassigned`, and `customer` roles with `403 Forbidden`.
   - Produces an immutable `IdentityContext` bound to the request `correlation_id` and derived `DataScope` (`admin_scope`, `risk_scope`, `business_scope`).
3. **Centralized 10-Step Permission & Identity Control Layer (`src/permissions/`):**
   - Enforces the exact Role × Agent matrix (`admin`, `risk_analyst`, `business_analyst`, `customer`, `unassigned`).
   - Validates server-injected `AgentExecutionContext`, agent-to-tool allowlists, operations, customer IDs/cross-customer scope, and configurable field-level allowlists + PII masking (`project_and_mask_records`).
4. **RLS-Preserving Data Access & Tool Gateway (`src/data_access/supabase_repo.py`, `src/tools/gateway.py`):**
   - Parameterized PostgREST client forwarding the authenticated user's bearer JWT (`apikey` + `Authorization: Bearer <user_jwt>`) so Supabase RLS remains active; zero raw SQL and zero service-role bypass.
   - `ApprovedToolGateway` ensures every tool invocation passes `PermissionEngine` before touching any data fetcher.
5. **Security Audit Logging (`src/audit/`):**
   - Immutable `AuditEvent` records with automatic credential/token/password scrubbing (`sanitize_audit_metadata`), covering auth, identity, agent, tool, scope, field, and permission violation events.
6. **Reusable FastAPI Security Dependencies (`src/api/dependencies.py`, `src/api/v1/audit.py`, `src/api/v1/tasks.py`):**
   - `get_bearer_token`, `get_identity_context`, `require_dashboard_roles`, `require_agent_access`, and `authorize_tool_request`.
   - Protected `GET /api/v1/audit/logs` (`admin` and `risk_analyst` only, role-scoped) and `/api/v1/agent/tasks*` (`401`/`403` enforced before `501` Phase 3 stub).

---

## 2. Verification Results

| Check | Command | Result |
| :--- | :--- | :--- |
| **Linter** | `.venv\Scripts\ruff.exe check src tests` | **Passed** (`All checks passed!`) |
| **Type Checker** | `.venv\Scripts\mypy.exe src` | **Passed** (`Success: no issues found in 50 source files`) |
| **Test Suite** | `.venv\Scripts\pytest.exe -v` | **60 passed in 0.44s** (47 new Phase 2 security tests + 13 Phase 1 tests) |

---

## 3. Implementation & Verification Matrix

### Fully Implemented
- Cryptographic JWT verification (JWKS `RS256`/`ES256` & `HS256`), claim validation, and `alg=none` rejection.
- Server-side `IdentityService` role/status resolution and immutable `IdentityContext`.
- 10-step fail-closed `PermissionEngine`, Role × Agent matrix, configurable `ToolPolicy` / `FieldPolicy`, field projection/masking, and `ApprovedToolGateway`.
- FastAPI security dependencies and standardized `401`/`403`/`404`/`422` JSON error responses.
- `AuditService` with credential scrubbing and `GET /api/v1/audit/logs`.

### Tested with Mocks (No Live Production Connections)
- JWKS key resolution (`_FakeJWKClient` with generated RSA-2048 keys) and HS256 token minting.
- `ProfileStore` lookups (`_FakeProfileStore` / `_MockStore`).
- Tool data fetchers (`ApprovedToolGateway` with synthetic test records).
- `InMemoryAuditRepository` for append-only audit event recording and querying.

### Requires Real Supabase Integration (Before/During Staging)
- Live JWKS fetch from `${SUPABASE_URL}/auth/v1/.well-known/jwks.json`.
- Live PostgREST `public.profiles` query under active Supabase RLS policies.
- Persistent PostgreSQL `agent_system.audit_logs` repository implementation.

### Unverified Database Schema Details
1. **Primary Key Column on `public.profiles`:** `SupabaseProfileStore` currently queries `id=eq.{user_id}&select=id,role,account_status`; whether the column is `id` or `user_id` must be verified against the live Supabase schema.
2. **Exact `account_status` Values:** Active status defaults to `["active"]` via `SUPABASE_ACTIVE_ACCOUNT_STATUSES`; exact enum/string values in production must be confirmed.
3. **Production Financial Table & Column Names:** `DEFAULT_TOOL_POLICIES` uses configurable placeholder field names (`customer_id`, `segment`, `risk_tier`, `balance`, etc.) and must be mapped to verified production table/column names before Phase 4–6 tool queries are enabled.

### Migration Requirements & Known Limitations
- **Migration Needed (Future Phase):** Create `agent_system.audit_logs` table with `INSERT`-only grants for the service role/writer (revoking `UPDATE`/`DELETE` to enforce DB-level tamper resistance).
- **Current Limitation:** In Phase 2, `InMemoryAuditRepository` is used by default, so audit logs are non-persistent across process restarts until the `agent_system` PostgreSQL migration is applied.
- **No Production Changes Made:** Zero existing financial tables or RLS policies were modified.
