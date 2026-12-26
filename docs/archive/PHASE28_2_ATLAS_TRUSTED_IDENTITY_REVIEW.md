# Phase 28.2 â€” SECURITY DEFINER Trusted Actor Identity Verification

**Date:** 2026-12-24  
**Scope:** Strictly READ-ONLY security review of `agent_system.gw_get_merchant_analytics` and `agent_system.gw_get_customer_segments` (`migrations/0005_phase18_2_atlas_and_public_rls.sql`).

---

## 1. Final Decision

**`SAFE TO PATCH`**

Within the NEXUS backend trust boundary (verified Supabase JWT + `public.profiles` lookup -> transaction-local `set_config(..., true)`), `gw_get_merchant_analytics` and `gw_get_customer_segments` safely establish and enforce actor identity and role.

---

## 2. Actor Identity & Role Provenance

In both `agent_system.gw_get_merchant_analytics` (`0005:80-81`) and `agent_system.gw_get_customer_segments` (`0005:166-167`):
- `v_actor_id UUID := agent_system.current_actor_user_id();` -> `NULLIF(pg_catalog.current_setting('nexus.actor_user_id', true), '')::uuid` (`0002:73-79`)
- `v_actor_role TEXT := agent_system.current_actor_role();` -> `NULLIF(pg_catalog.current_setting('nexus.actor_role', true), '')` (`0002:81-87`)

**Origin:** Neither `v_actor_id` nor `v_actor_role` comes from SQL function arguments or `current_user`. Both originate from **transaction-local custom PostgreSQL GUC settings** (`nexus.actor_user_id`, `nexus.actor_role`) set by `PostgresUnitOfWork.set_actor_context()` (`src/data_access/db.py:229-271`).

---

## 3. Authenticated API Flow (Safe Code Paths)

1. **Bearer JWT Extraction & Verification:** `get_bearer_token` (`src/api/dependencies.py`) -> `SupabaseJWTVerifier.verify(token)` (`src/identity/resolver.py:41-52`) cryptographically verifies signature, `iss`, `aud`, and `exp`.
2. **Server-Side Role & Status Lookup:** `SupabaseProfileStore.get_user_profile(user_id=claims.user_id, user_jwt=token)` (`src/data_access/supabase_repo.py:155-198`) queries `public.profiles` via PostgREST using the user's JWT (preserving RLS), normalizes `role` via `normalize_profile_role()`, and enforces `account_status == "active"`.
3. **Immutable `IdentityContext`:** `IdentityService.resolve_identity` returns an immutable `IdentityContext(user_id, role, authorized_scope)`. Client headers, query params, and request bodies cannot override `user_id` or `role`.
4. **Transaction-Local GUC Propagation:** `PostgresDatabase.unit_of_work(actor_user_id=..., actor_role=...)` (`src/data_access/db.py:210-271`) validates `actor_role` against `{"admin", "business_analyst", "risk_analyst", "customer", "unassigned"}` and executes `set_config(..., true)` (`is_local = true`).
5. **Pool Reuse & Rollback Safety:** Because `is_local = true` binds GUCs to the current transaction, `COMMIT` or `ROLLBACK` at `unit_of_work()` exit automatically clears `nexus.actor_*` before returning the connection to `AsyncConnectionPool`.

---

## 4. Spoofing Attack Scenarios & Existing Security Controls

| Attack Scenario | Mitigation / Outcome |
| :--- | :--- |
| **Client supplies fake `role` or `user_id` in HTTP payload/headers** | **Blocked.** Ignored by `IdentityService` (`public.profiles` + verified JWT only) and `AgentTaskCreateRequest` (`extra="forbid"`). |
| **Stale actor context leaked across pooled connections** | **Blocked.** `set_config(..., true)` (`is_local=true`) clears automatically on `COMMIT`/`ROLLBACK` (verified in `tests/phase21/test_phase21_runtime_db_audit.py`). |
| **API pool impersonating Worker (`is_worker=True`)** | **Blocked.** `PostgresDatabase.unit_of_work()` raises `PermissionError` when `self._role != "worker"`. |
| **Unauthorized role (`risk_analyst`, `customer`, `unassigned`, `NULL`)** | **Blocked.** `gw_get_*` raises `ERRCODE = '42501'` (`v_actor_id IS NULL OR v_actor_role NOT IN ('admin', 'business_analyst')`). |
| **Direct SQL execution on a compromised `nexus_api_login` / `nexus_worker_login` connection** | **Architectural Trust Boundary:** Any session connected as `nexus_api_login` *can* run `SELECT set_config('nexus.actor_role', 'admin', true)` directly in SQL because PostgreSQL custom GUCs are session-writable, and `gw_get_*` does not re-query `public.profiles`. **Blast radius is bounded:** `gw_get_*` only return non-PII, k-anonymized (`>= 5`), 7-day-window, 30/hr-budgeted aggregates (identical for `admin` and `business_analyst`), with zero `public.*` write capability. |

---

## 5. Privileged Function Ownership (`postgres` vs. Dedicated Role)

- **Assessment:** Retaining `postgres` as the `SECURITY DEFINER` owner of `gw_get_merchant_analytics` and `gw_get_customer_segments` is **appropriate** (consistent with `PHASE18_3_4_LOCAL_MIGRATION_HARDENING_REPORT.md` Option 2 and `agent_system.read_user_profile_status(UUID)` in `0002`).
- **Why not a separate `nexus_atlas_owner` role?** A `NOBYPASSRLS` owner would require adding `SELECT` grants and RLS policies for `nexus_atlas_owner` on `public.customers`, `public.transactions`, and `public.merchants`, expanding the `public.*` RLS surface and complicating rollback without meaningfully improving security over `postgres`-owned `SECURITY DEFINER` with `SET search_path = ''` and zero dynamic SQL.

---

## 6. Recommended Remediation

1. Apply the **Phase 28.1 `0005` patch** (explicit `anon`/`authenticated` revokes on `atlas_query_budgets` & `atlas_query_audit`, plus `p_atlas_query_audit_admin_select` policy).
2. *(Optional defense-in-depth for direct DB credential compromise)*: `gw_get_*` could optionally cross-check `agent_system.read_user_profile_status(v_actor_id)` inside PostgreSQL to confirm `role IN ('admin', 'business_analyst')` and `account_status = 'active'` in `public.profiles` (noting that local unit tests using synthetic UUIDs without `public.profiles` rows would then need profile fixtures).
3. Keep `DATABASE_URL` (`nexus_api_login`) and `WORKER_DATABASE_URL` (`nexus_worker_login`) strictly restricted to backend services (never exposed to clients).
