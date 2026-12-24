# Database Identity Context Design

## Architecture Comparison
1. **Direct PostgreSQL (`PostgresDatabase` + `nexus_api_role`) with Transaction-Local Claims:**
   - `PostgresUnitOfWork.set_actor_context(...)` (`src/data_access/db.py`) executes `set_config(..., %s, true)` (`is_local=true`) for:
     - `nexus.actor_user_id`, `nexus.actor_role`, `nexus.actor_scope`, `nexus.is_worker`
     - `request.jwt.claim.sub`, `request.jwt.claims` (`{"sub":"<uuid>","role":"authenticated"}`)
   - Resets automatically on `COMMIT` / `ROLLBACK` (safe for Supavisor transaction pooling and `AsyncConnectionPool`).
   - Requires `nexus_api_role` to have narrow `SELECT` grants on verified `public` tables for `SECURITY INVOKER` `gw_*` functions to read them under `public` RLS.
2. **Supabase PostgREST (`SupabasePostgRESTRepository` + caller `user_jwt`):**
   - Already implemented (`src/data_access/supabase_repo.py`); PostgREST natively populates `auth.uid()` and `role = authenticated` from the caller's JWT without granting `nexus_api_role` direct `public` table access.
   - Best for synchronous API-path reads; not usable in async background workers after JWT expiry.

## Coroutine-Local Actor Propagation (`ApprovedToolGateway` → `PostgresReadOnlyToolSource`)
- `ApprovedToolGateway.invoke` binds `_ACTIVE_GATEWAY_IDENTITY` (`ContextVar`) and resets it in `finally`.
- `PostgresReadOnlyToolSource` validates `IdentityContext` (`active`, non-`customer`/`unassigned`, `ROLE_TO_SCOPE` match) before opening `unit_of_work(actor_user_id=..., actor_role=..., actor_scope=...)`.
