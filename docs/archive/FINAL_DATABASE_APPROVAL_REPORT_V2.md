# Final Database Approval Report V2 — NEXUS Phase 15

**Overall Migration Review Decision:**
- **Migrations `0001` & `0002`:** **GO (Subject to Owner M1/M2 Approval Gate & Collision Check)**
- **Migration `0003` (`0003_milestone3_readonly_data_gateway.sql`):** **NO-GO** *(Blocked on Finding 3: FinSight `public` schema-only export required before `0003` can be verified against real table/column names and `customer_id` types).*

---

## Finding-by-Finding Classification

| # | Finding | Classification | Evidence |
|---|---|---|---|
| **1** | `auth.uid()` is `NULL` on direct Postgres | **RESOLVED LOCALLY, LIVE VERIFICATION REQUIRED** | `PostgresUnitOfWork.set_actor_context` (`src/data_access/db.py`) now sets `request.jwt.claim.sub` and `request.jwt.claims` (`{"sub": ..., "role": "authenticated"}`) with `is_local=true` alongside `nexus.actor_*`. Requires isolated/live DB verification and `public` `SELECT` grants for `nexus_api_role`. |
| **2** | Actor context propagation in `PostgresReadOnlyToolSource` | **RESOLVED AND TESTED** | `ApprovedToolGateway` (`src/tools/gateway.py`) binds coroutine-local `ContextVar`; `PostgresReadOnlyToolSource` (`src/data_access/live_tool_fetchers.py`) fails closed on missing/inactive/restricted/mismatched actors and passes `actor_user_id`, `actor_role`, `actor_scope` into `unit_of_work`. |
| **3** | FinSight `public` schema & `CUST-xxxx` mismatch | **BLOCKED BY MISSING EXTERNAL INFORMATION** | Zero FinSight `public` DDL exists in this repository. Minimum schema-only export requested in `DATABASE_SCHEMA_REQUIREMENTS.md`. |
| **4** | Complete rollback for `0001`, `0002`, `0003` | **RESOLVED AND TESTED** | `scripts/db/rollback_agent_system.sql` drops all `0003`/`0002`/`0001` `agent_system` objects without `CASCADE` (`DROP SCHEMA ... RESTRICT`); `scripts/db/rollback_nexus_roles.sql` drops `nexus_worker_role` and `nexus_api_role`. |

---

## Verification Summary
- **Phase 14 & 15 Tests:** `17 passed, 0 failed`
- **Full Offline Pytest Suite:** `513 passed, 0 failed, 3 skipped` (`NEXUS_TEST_DATABASE_URL` unset)
- **Ruff:** `All checks passed!`
- **Mypy:** `Success: no issues found in 104 source files`
- **Python Compilation & `git diff --check`:** Passed (`0`)
