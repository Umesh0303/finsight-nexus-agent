# Final Database Approval Report — NEXUS Phase 15

**Recommendation:** **NO-GO** *(Blocked on 4 Critical/High compatibility and identity-propagation findings below; safe for review only, NOT ready to apply to the live FinSight Supabase database as-is.)*

---

## 1. Migration-by-Migration Review

1. **`migrations/0001_milestone1_agent_system_core.sql` — SAFE WITH PREREQUISITES (M1):**
   - Creates `agent_system` schema, `fencing_token_seq`, 9 core tables, append-only `audit_logs` trigger (`trg_audit_logs_append_only`), `CHECK (is_mock = TRUE)`, and revokes `PUBLIC`, `anon`, and `authenticated`.
   - Does not touch `public` schema.
   - Blocked only on owner M1 backup/risk gate and collision check (`scripts/db/pre_migration_collision_check.sql`).
2. **`migrations/0002_milestone2_runtime_roles_and_rls.sql` — SAFE WITH PREREQUISITES (M2):**
   - Creates `nexus_api_role` and `nexus_worker_role` (`NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`), enables & forces RLS on all 9 `agent_system` tables, adds `SET search_path = ''` transaction-local helpers, and adds `agent_system.read_user_profile_status(UUID)` (`SECURITY DEFINER`, `SET search_path = ''`, `REVOKE ALL ... FROM PUBLIC`, `GRANT EXECUTE ... TO nexus_api_role, nexus_worker_role`).
   - Leaves `public` schema untouched.
3. **`migrations/0003_milestone3_readonly_data_gateway.sql` — NO-GO / REQUIRES REMEDIATION:**
   - Uses `SECURITY INVOKER`, `SET search_path = ''`, `REVOKE ALL ... FROM PUBLIC`, and `GRANT EXECUTE ... TO nexus_api_role, nexus_worker_role`.
   - **Blocking defects identified below** prevent it from working safely or accurately against the live FinSight `public` schema without remediation.

---

## 2. Exact Permissions Matrix

| Role | `agent_system` Schema | `public` Tables | Allowed `gw_*` Functions |
|---|---|---|---|
| `PUBLIC` / `anon` / `authenticated` | **NONE** (`REVOKE ALL`) | Existing FinSight RLS | **NONE** (`REVOKE ALL`) |
| `nexus_api_role` (with `actor_role=admin`) | `USAGE`, `SELECT/INSERT/UPDATE` (no `UPDATE/DELETE` on `audit_logs`) | Requires explicit `SELECT` + RLS compatibility | All 5 `gw_get_*` |
| `nexus_api_role` (with `actor_role=risk_analyst`) | Same (RLS-scoped to own/scope) | Same | `gw_get_account_balances`, `gw_get_transaction_history`, `gw_get_fraud_alerts` |
| `nexus_api_role` (with `actor_role=business_analyst`) | Same (RLS-scoped to own/scope) | Same | `gw_get_merchant_analytics`, `gw_get_customer_segmentation` |
| `nexus_api_role` (with `actor_role=customer` / `unassigned` / unset) | Denied by RLS | Denied | **0 rows / Denied** |
| `nexus_worker_role` | `USAGE`, worker table grants, `fencing_token_seq` | Read-only via `is_worker=true` / `read_user_profile_status` | Background execution only |

---

## 3. RLS & Identity-Context Explanation

- `PostgresDatabase.unit_of_work(...)` (`src/data_access/db.py`) sets transaction-local `nexus.actor_user_id`, `nexus.actor_role`, `nexus.actor_scope`, and `nexus.is_worker` via `set_config(..., %s, true)` (`is_local=true` for Supavisor transaction-pooler safety).
- **Critical Finding:** Direct `psycopg` connections as `nexus_api_role` do **not** go through PostgREST, so Supabase's `auth.uid()` (`request.jwt.claim.sub`) evaluates to **`NULL`** unless `request.jwt.claim.sub` / `request.jwt.claims` is also propagated or `public` RLS policies explicitly support `nexus_api_role` / a verified `SECURITY DEFINER` gateway.

---

## 4. Security Vulnerabilities & Blocking Findings

1. **[CRITICAL — Functional/RLS Blocker] `auth.uid()` Evaluates to `NULL` & Missing `public` `SELECT` Grants:**
   - `0003` uses `SECURITY INVOKER`, which requires `nexus_api_role` to have `SELECT` on `public.accounts`, `public.transactions`, `public.fraud_alerts`, `public.merchant_metrics`, and `public.customer_segments` AND requires `public` RLS policies to recognize the caller. Currently `0002`/`0003` grant **no** `SELECT` on `public.*` and `PostgresDatabase` does not set `request.jwt.claim.sub`.
2. **[HIGH — Missing Actor Context in `PostgresReadOnlyToolSource`] (`src/data_access/live_tool_fetchers.py`):**
   - `PostgresReadOnlyToolSource._query_gateway` calls `self._db.unit_of_work()` without `actor_user_id`, `actor_role`, or `actor_scope`, so `agent_system.current_actor_role()` is `NULL` inside `0003` functions.
3. **[HIGH — Unverified `public` Schema & `CUST-xxxx` Type Mismatch]:**
   - No FinSight `public` schema DDL exists in this repository to confirm table/column names (`accounts`, `transactions`, `fraud_alerts`, `merchant_metrics`, `customer_segments`) or whether `customer_id` in `public` is `UUID` or `TEXT` (`CUST-xxxx`).
4. **[MEDIUM — Incomplete Rollback Script for `0002`/`0003`]:**
   - `scripts/db/rollback_agent_system.sql` only drops `0001` objects; `DROP SCHEMA agent_system RESTRICT` will abort if `0002`/`0003` functions exist unless those functions and roles are explicitly dropped first.

---

## 5. Required Changes Before `GO`

1. Inspect the actual FinSight `public` schema DDL and RLS policies (owner-supplied schema dump or read-only inspection).
2. Align `0003` table/column names and `customer_id` type (`UUID` vs `TEXT` `CUST-xxxx`) with the verified `public` schema.
3. Either:
   - Propagate `request.jwt.claim.sub` / `role` into `PostgresUnitOfWork.set_actor_context` + grant narrow `SELECT` on `public` tables to `nexus_api_role` (preserving `SECURITY INVOKER` + `public` RLS), **OR**
   - Use hardened `SECURITY DEFINER` gateway functions owned by a non-superuser owner with `SET search_path = ''`, explicit `agent_system.current_actor_*` checks, and `REVOKE ALL ... FROM PUBLIC`.
4. Update `PostgresReadOnlyToolSource._query_gateway` to require and propagate `actor_user_id`, `actor_role`, and `actor_scope` into `self._db.unit_of_work(...)`.
5. Update `scripts/db/rollback_agent_system.sql` to drop `0002`/`0003` functions before `DROP SCHEMA agent_system RESTRICT`.

---

## 6. Deployment Order & Rollback Plan

- **Deployment Order (Only After Remediation & Owner Approval):**
  1. `scripts/db/pre_migration_collision_check.sql` (read-only)
  2. `migrations/0001_milestone1_agent_system_core.sql`
  3. `migrations/0002_milestone2_runtime_roles_and_rls.sql` + provision login roles bound to `nexus_api_role` / `nexus_worker_role`
  4. Remediated `migrations/0003_milestone3_readonly_data_gateway.sql`
  5. `scripts/db/post_migration_verify.sql`
- **Rollback Plan:** Execute updated `scripts/db/rollback_agent_system.sql` (drops `0003`/`0002`/`0001` objects inside `agent_system` only using `RESTRICT`, leaving `public` untouched).

---

## 7. DBA Approval Checklist

- [ ] Pre-migration collision check passed (`agent_system` absent or clean).
- [ ] M1 backup/risk posture explicitly accepted by owner.
- [ ] Live FinSight `public` schema table/column names & `customer_id` type verified.
- [ ] `auth.uid()` / `public` RLS compatibility with `nexus_api_role` verified.
- [ ] `PostgresReadOnlyToolSource` updated to pass `actor_user_id`, `actor_role`, `actor_scope`.
- [ ] `rollback_agent_system.sql` updated for `0002`/`0003` functions.
- [ ] Isolated `NEXUS_TEST_DATABASE_URL` run passes all 3 live PostgreSQL tests.
