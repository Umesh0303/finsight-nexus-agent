# Phase 29.2 — ATLAS Staging Execution Runbook

**Target Migration:** `migrations/0009_phase29_atlas_live_aggregate_gateway.sql`
**Rollback Script:** `migrations/rollback_0009_phase29_atlas_live_aggregate_gateway.sql`

---

## 1. Staging Project Identification & Protection
- **NEVER execute against the production FinSight Supabase project.**
- Explicitly confirm the target Supabase project reference in the Dashboard URL / SQL Editor before running any statement.
- Ensure `NEXUS_TEST_DATABASE_URL` / staging DSN does not share a project ref with `DATABASE_URL` if running automated tests.

## 2. Backup / Snapshot Confirmation
- Confirm an active Supabase PITR restore point or manual snapshot exists on the dedicated staging project before proceeding.

## 3. Database Identity & Dependency Preflight *(Inspect Only)*
Run `phase29_2_staging_preflight.sql` in the Staging Supabase SQL Editor:
- Query 1: Confirm staging `database_name`, `current_user = 'postgres'`, PostgreSQL 13+.
- Query 2–3: Confirm `agent_system` schema and `current_actor_user_id()`, `current_actor_role()`, `current_actor_is_worker()` exist.
- Query 4: Confirm `nexus_api_role`, `nexus_worker_role`, `nexus_api_login`, `nexus_worker_login` exist with `rolsuper = false`, `rolbypassrls = false`.
- Query 5–6: Confirm `PUBLIC`/`anon`/`authenticated` have zero `agent_system` grants.
- Query 7: Confirm `public.merchants(merchant_id, merchant_name, category, merchant_city)`, `public.customers(customer_id, segment)`, and `public.transactions(transaction_id, customer_id, merchant_id, txn_datetime, amount_inr)` exist.

## 4. Migration Execution *(Human Operator Only)*
In the **Staging** Supabase SQL Editor, execute:
```sql
-- Execute full contents of:
-- migrations/0009_phase29_atlas_live_aggregate_gateway.sql
```
Confirm `Success` (the `BEGIN; ... COMMIT;` block rolls back atomically if any preflight assertion fails).

## 5. Post-Migration Verification *(Inspect Only)*
Run `phase29_atlas_verify.sql` and confirm:
1. Both `gw_get_merchant_analytics` and `gw_get_customer_segments` exist, `security_definer = true`, `proconfig` contains `search_path=`.
2. `routine_privileges` shows `EXECUTE` only for `nexus_api_role` and `nexus_worker_role`.
3. `atlas_query_budgets` and `atlas_query_audit` have `rls_enabled = true` and `rls_forced = true`.
4. Zero `PUBLIC`/`anon`/`authenticated` grants and zero `INSERT`/`UPDATE`/`DELETE` grants for runtime roles.

## 6. Negative & Functional Authorization Tests
Execute the staging SQL/application checks defined in `PHASE29_2_STAGING_SECURITY_TEST_PLAN.md` (unauthorized roles `42501`, missing actor context, paired/7-day date errors, cohort `< 5`, 31st query `54000`, audit logging).

## 7. Rollback Decision & Command *(Rollback Only)*
Trigger rollback immediately if any verification query in Step 5 fails or unauthorized access succeeds:
```sql
-- Execute full contents of:
-- migrations/rollback_0009_phase29_atlas_live_aggregate_gateway.sql
```

## 8. Evidence Collection & Completion Criteria
Record redacted `phase29_atlas_verify.sql` outputs and staging test pass/fail counts. Phase 29 staging is complete only when all 5 verify queries and all staging security tests pass.
