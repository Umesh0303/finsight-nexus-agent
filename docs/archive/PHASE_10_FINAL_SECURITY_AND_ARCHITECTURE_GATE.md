# Phase 10 — Final Security and Architecture Gate

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Audit Scope:** Final Read-Only Gate Review (`ADR-01`–`ADR-08`, `SECURITY DEFINER`/RLS, Fencing Tokens, Outbox/Transactions, LangGraph Checkpoints)
**Baseline Commit:** `bd3b586b3707460a9d9032b0c49fda39a418dc93`
**Overall Gate Verdict:** **APPROVED WITH CONDITIONS**
**Milestone 1 Technical Authorization:** **AUTHORIZED (Subject to Required Corrections Below)**

---

## 1. Findings

### HIGH-GATE-01 — Redis `INCR` Fencing Tokens Are Unsafe Across Ephemeral Redis Restarts *(Confirmed Design Defect)*
- **References:** `docs/PHASE_10_REDIS_AND_DISTRIBUTED_COORDINATION.md` (§2), `docs/PHASE_10_BACKUP_AND_DISASTER_RECOVERY.md` (§1).
- **Technical Evidence:** Because Redis is explicitly configured as ephemeral (no durable RDB/AOF guarantee), a Redis restart or failover resets `nexus:{env}:fencing:{resource_key}` to `0`. A new Worker B acquiring a lock receives `fencing_token = 1`, while stalled Worker A holds a pre-restart stale `fencing_token = 5`. A PostgreSQL check `WHERE fencing_token <= $ft` would reject valid Worker B (`1`) and allow stale Worker A (`5`).
- **Required Correction:** Generate monotonic fencing tokens from a durable **PostgreSQL sequence** (`agent_system.fencing_token_seq`) via `nextval('agent_system.fencing_token_seq')` when claiming a task/lock in PostgreSQL, and enforce `WHERE fencing_token = $active_ft` (exact lease match) or `WHERE fencing_token < $new_ft` in `UnitOfWork` writes.

### MED-GATE-01 — `agent_system.read_user_profile_status` & `set_config` Hardening Incomplete *(Missing Design Specification)*
- **References:** `docs/PHASE_10_SECURITY_AND_AUTHENTICATION_DESIGN.md` (§3 `ADR-07`).
- **Technical Evidence:** The specification names `agent_system.read_user_profile_status(p_user_id)` and `SET LOCAL request.jwt.claims`, but omits:
  1. `SET search_path = ''` (with fully qualified `public.profiles`) on the `SECURITY DEFINER` function.
  2. `REVOKE ALL ON FUNCTION agent_system.read_user_profile_status(uuid) FROM PUBLIC;` and explicit `GRANT EXECUTE` solely to `nexus_worker_role` / `nexus_api_role` (preventing user-ID/role enumeration by authenticated callers).
  3. Using parameterized `SELECT set_config('request.jwt.claims', jsonb_build_object(...)::text, true)` (`is_local = true`) inside an explicit `BEGIN ... COMMIT/ROLLBACK` block rather than raw `SET LOCAL` string interpolation.
  4. Disabling `psycopg` prepared statements (`prepare_threshold=None`) for Supabase Supavisor transaction-mode pooling (`ADR-06`).

### MED-GATE-02 — Outbox Dead-Letter Threshold & `AsyncPostgresSaver` Pooler Compatibility *(Missing Specification / Staging Validation)*
- **References:** `docs/PHASE_10_DATABASE_AND_PERSISTENCE_DESIGN.md` (§2 `task_outbox`, §3).
- **Technical Evidence:** `task_outbox` defines `dead_letter` status without specifying a max-attempt threshold (recommend `attempts >= 10` -> `dead_letter` + High alert). Additionally, `langgraph-checkpoint-postgres` (`AsyncPostgresSaver`) must be validated against Supavisor transaction-mode pooling (`prepare_threshold=None`) in Milestone 4.

### LOW-GATE-01 — Checkpoint Data Minimization Verification
- **References:** `src/orchestration/state.py#L17-L32`, `docs/PHASE_10_DATABASE_AND_PERSISTENCE_DESIGN.md` (§3).
- **Evidence:** `NexusGraphState` stores `IdentityContext` (no raw JWT) and `SubAgentResponse`s; Milestone 4 tests must assert `JsonPlusSerializer(allowed_objects=[...])` rejects any unlisted class and that `thread_id == str(task_id)` + `read_user_profile_status` execute before resuming nodes.

---

## 2. Architecture Decision Register (`ADR-01`–`ADR-08`) Gate Decisions

| ADR | Decision | Gate Verdict | Technical Justification & Conditions |
|---|---|---|---|
| **ADR-01** | Separate Render Background Worker | **APPROVE** | Eliminates in-process `asyncio.create_task` loss during Web deploys/restarts. |
| **ADR-02** | Postgres authoritative + Redis ephemeral split | **APPROVE WITH CONDITIONS** | Move monotonic fencing-token generation from Redis `INCR` to `agent_system.fencing_token_seq` (`HIGH-GATE-01`). |
| **ADR-03** | Fail-closed (`503`) on Redis outage | **APPROVE** | Prevents distributed rate-limit and execution-lock bypass during Redis outages. |
| **ADR-04** | Render Key Value (Managed Redis) | **APPROVE WITH CONDITIONS** | Private-network latency is optimal; verify current Render plan pricing, memory, and connection limits prior to M5. |
| **ADR-05** | Mock-only execution (`MOCK_ADAPTER`) | **APPROVE** | Preserves zero live financial mutation risk throughout Phase 10. |
| **ADR-06** | Supabase Connection Pooler | **APPROVE WITH CONDITIONS** | Compatible with `set_config(..., is_local=true)` in transaction mode if `prepare_threshold=None` is configured for `psycopg`; validate `AsyncPostgresSaver` in M4. |
| **ADR-07** | `read_user_profile_status` + `set_config` local claims | **APPROVE WITH CONDITIONS** | Safe iff `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`, explicit role `GRANT`, and `set_config(..., true)` are enforced in M2 DDL (`MED-GATE-01`). |
| **ADR-08** | Provisional RPO `<= 5m` / RTO `<= 30m` | **APPROVE WITH CONDITIONS** | Achievable only with Supabase PITR-enabled tier + quarterly staging restore drills verified prior to production. |

---

## 3. Remaining Staging Validation Requirements

1. Validate `AsyncPostgresSaver` (`langgraph-checkpoint-postgres`) + `psycopg` (`prepare_threshold=None`) through Supabase Supavisor transaction pooling (M4).
2. Execute live `read_user_profile_status` + `PUBLIC` revoke + cross-customer RLS negative tests on staging Supabase (M2).
3. Verify `<FINSIGHT_RAG_SERVICE_URL>` OpenAPI path, auth header, and schema (M6).
4. Run `locust`/`k6` socket load tests, Redis outage fail-closed test, and PITR restore drill in staging (M8).

---

## 4. Milestone 1 Technical Readiness Conclusion

**Milestone 1 (`Postgres*Repository` + `UnitOfWork`) is technically authorized to proceed** once `HIGH-GATE-01` (PostgreSQL `fencing_token_seq`) and `MED-GATE-01`/`MED-GATE-02` are applied in the M1/M2 implementation specs. No source code, tests, dependencies, migrations, or cloud resources were modified during this review.
