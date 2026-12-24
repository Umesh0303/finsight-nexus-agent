# Database Identity Context Design V2 — NEXUS Phase 15

**Status:** **RESOLVED LOCALLY — LIVE VERIFICATION REQUIRED** (identity propagation); **BLOCKED BY MISSING RLS POLICIES** on `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`.

---

## 1. Trusted Identity Resolution Chain

1. **Verified Supabase JWT (`SupabaseJWTVerifier`)**: Verifies signature, `iss`, `aud`, `exp`, `nbf`; extracts `sub` (`user_id: UUID`). Frontend-supplied `customer_id`, `role`, or `user_id` are never trusted.
2. **Server-Side Profile Mapping (`public.profiles`)**: Resolves `profiles.id` (`UUID`) → `role`, `account_status`, and `customer_id` (`TEXT`, kept separate from `user_id: UUID`).
3. **Fail-Closed Checks**: Missing profile, inactive account, `customer`/`unassigned` role, missing customer mapping when required, or mismatched `customer_id` immediately denies access.
4. **Transaction-Local Context (`PostgresUnitOfWork.set_actor_context`)**: Sets `nexus.actor_*` and `request.jwt.claim.sub`, `request.jwt.claim.role`, `request.jwt.claims` with `is_local=true` inside `SET TRANSACTION READ ONLY`.

> **Critical:** Transaction-local GUCs are **not** cryptographic authentication. Trust depends on server-side JWT verification before `unit_of_work`, strict allowlisted/parameterized gateway SQL, and `is_local=true` transaction scoping.

---

## 2. Evaluation of Alternative Database Access Architectures

| Dimension | Option A: Supabase PostgREST (`SupabasePostgRESTRepository` + User JWT + RLS) | Option B: Dedicated PG Runtime Roles (`nexus_api_role`/`nexus_worker_role` + New `public` RLS) | Option C: `SECURITY INVOKER` RPC (`agent_system.gw_*` + New `public` RLS) |
|---|---|---|---|
| **Authentication Trust Boundary** | Native Supabase PostgREST verifies user JWT cryptographically on every HTTP request. | Direct PG pool (`psycopg`) relies on backend JWT verification + `is_local=true` GUCs (`request.jwt.claim.*`). | Direct PG pool (`psycopg`) relies on backend JWT verification + `is_local=true` GUCs + `current_actor_role()`. |
| **Customer & Analyst Scope Enforcement** | Enforced by `public` RLS policies using `auth.uid()`, `is_admin()`, `is_active_user()`, and `profiles.role`. | Enforced by `public` RLS policies on `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`. | Enforced by BOTH `agent_system.gw_*` role predicates AND underlying `public` RLS (`SECURITY INVOKER`). |
| **Can Caller Spoof Identity?** | No (PostgREST validates JWT signature; `customer_id` resolved from `profiles`). | No if SQL is restricted to `agent_system` functions/views; **YES if untrusted caller can run arbitrary SQL / `set_config`**. | No, because `PostgresReadOnlyToolSource` only calls allowlisted `gw_*` functions with parameterized args. |
| **RLS Behavior for Runtime Role** | Runs as `authenticated`; currently **blocked** on 5 financial tables because **0 RLS policies exist**. | Runs as `nexus_api_role` (`NOBYPASSRLS`); currently **blocked** because role does not exist and **0 RLS policies exist**. | Runs as caller (`nexus_api_role`); currently **blocked** because role does not exist and **0 RLS policies exist**. |
| **Connection-Pool Isolation** | Stateless HTTP per request (zero pool GUC leakage risk). | `is_local=true` resets GUCs on `COMMIT`/`ROLLBACK` (Supavisor transaction-pool safe). | `is_local=true` resets GUCs on `COMMIT`/`ROLLBACK` (Supavisor transaction-pool safe). |
| **Required Grants & Policies** | RLS policies on 5 financial tables for `authenticated` (`SELECT` only). | `CREATE ROLE nexus_api_role/nexus_worker_role`, `USAGE`/`SELECT` on `public`, + RLS policies on 5 tables. | Same as Option B + `EXECUTE` on `agent_system.gw_*` + `REVOKE ALL FROM PUBLIC`. |
| **Operational Risks & Rollback** | Low DB footprint (no new PG roles); rollback is dropping RLS policies on `public`. | Requires new PG roles + `public` RLS migration; rollback via `rollback_nexus_roles.sql` + dropping policies. | Same as Option B + dropping `0003` functions via `rollback_agent_system.sql`. |

**Recommendation:** Option A (PostgREST with verified user JWT) avoids direct PG GUC trust assumptions, while Option B/C (`nexus_api_role` + `SECURITY INVOKER`) provides stronger schema-bound query shaping in `agent_system`. **All three options are currently BLOCKED** until explicit `SELECT` RLS policies are designed and approved for `customers`, `accounts`, `transactions`, `fraud_alerts`, and `merchants`. Never use `service_role`.
