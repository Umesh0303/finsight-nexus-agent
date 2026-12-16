# Phase 10 — Independent Architecture Audit Report

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Audit Type:** Independent Read-Only Architecture & Compatibility Review
**Baseline Commit:** `bd3b586b3707460a9d9032b0c49fda39a418dc93`
**Overall Verdict:** **APPROVED WITH CONDITIONS**

---

## 1. Executive Summary

The Phase 10 architecture and deployment plan preserves the 4-agent model (`NEXUS` sole orchestrator; `FINN`, `SHERLOCK`, `ATLAS`), Phase 2 `IdentityContext` / `PermissionEngine` / `ApprovedToolGateway`, Phase 8 HITL separation of duties, and mock-only execution (`MOCK_ADAPTER`, `is_mock=True`). However, cross-checking the 14 planning documents against the actual repository (`src/data_access/supabase_repo.py`, `src/orchestration/state.py`, `src/memory/task_store.py`, `src/approvals/repository.py`, `pyproject.toml`, `Dockerfile`) identified **3 High**, **2 Medium**, and **2 Low** findings that must be addressed before or during Milestones 1–4.

---

## 2. Findings (Classified & Evidence-Based)

### HIGH-01 — Worker User-JWT & RLS Propagation Gap *(Confirmed Design Defect / Missing Specification)*
- **References:** `docs/PHASE_10_SECURITY_AND_AUTHENTICATION_DESIGN.md` (§1, §3), `docs/PHASE_10_RENDER_DEPLOYMENT_ARCHITECTURE.md` (§2), `src/data_access/supabase_repo.py#L39-L135`.
- **Evidence:** `SupabaseProfileStore.get_user_profile` and `SupabasePostgRESTRepository.fetch_scoped` require `user_jwt` to preserve Supabase RLS. When a task executes asynchronously on the **Render Background Worker**, or when an `admin` calls `/execute` (requiring live `public.profiles` revalidation for `requester_user_id`), the caller's raw JWT is either unavailable or risks expiring/leaking if stored in `agent_tasks` or Redis.
- **Remediation:** Explicitly forbid persisting raw user JWTs in `agent_tasks`/Redis; define a strictly scoped server-side profile-reader (`SECURITY DEFINER` RPC or service-role lookup limited to `public.profiles` by `user_id`) for Worker/execution-time status revalidation, and define how Worker data fetches propagate scoped customer authorization.

### HIGH-02 — Missing Transactional Outbox / Sweep for Task Dispatch *(Missing Design Specification)*
- **References:** `docs/PHASE_10_SYSTEM_ARCHITECTURE.md` (§3 step 3), `docs/PHASE_10_DATABASE_AND_PERSISTENCE_DESIGN.md` (§2 `agent_tasks`).
- **Evidence:** `submit_agent_task` commits `TaskRecord(status='queued')` to PostgreSQL and then pushes `task_id` to Redis. A crash or transient Redis failure between DB `COMMIT` and Redis push strands tasks permanently in `queued`.
- **Remediation:** Add an `agent_system.task_outbox` table (or a mandatory Worker sweep polling `agent_tasks WHERE status = 'queued' AND created_at < now() - interval '5 seconds'`) so Redis serves only as a fast wake-up signal and never as the sole dispatch record.

### HIGH-03 — LangGraph `AsyncPostgresSaver` Serialization & Checkpoint Identity Revalidation *(Confirmed Design Defect / Compatibility Risk)*
- **References:** `docs/PHASE_10_DATABASE_AND_PERSISTENCE_DESIGN.md` (§2 `langgraph_checkpoints`), `src/orchestration/state.py#L17-L32`, `src/orchestration/graph.py#L25`.
- **Evidence:** `NexusGraphState` stores Pydantic v2 models (`IdentityContext`, `ExecutionPlan`, `AgentExecutionContext`, `SubAgentResponse`, `AggregatedTaskResult`) and `UUID`s. Pytest already emits `LangChainPendingDeprecationWarning` regarding `allowed_objects` on `JsonPlusSerializer`. Furthermore, resuming a checkpointed task after worker restart would reuse a stale serialized `IdentityContext`.
- **Remediation:** Explicitly configure `JsonPlusSerializer(allowed_objects=...)` (or JSON-safe state DTOs) for `AsyncPostgresSaver`, and require live `public.profiles` revalidation (`account_status == 'active'`) upon checkpoint resume before invoking any sub-agent.

### MED-01 — Redis Fencing Tokens & Repository Transaction Boundaries *(Missing Design Specification)*
- **References:** `docs/PHASE_10_REDIS_AND_DISTRIBUTED_COORDINATION.md` (§2), `src/approvals/repository.py#L30-L32`.
- **Evidence:** Lua compare-and-delete `owner_token` prevents premature unlock, but does not pass a monotonic **fencing token** (`INCR`) to PostgreSQL writes to block a stalled worker whose 30s lock expired. Also, `ApprovalRepository.update_approval(action_id, approval_request)` lacks an explicit transaction/unit-of-work boundary for `SELECT ... FOR UPDATE`.
- **Remediation:** Introduce a `UnitOfWork` / transaction context (or `SELECT ... FOR UPDATE` inside `PostgresApprovalRepository.submit_decision_atomic`) and monotonic fencing/version checks on `approval_requests` and `task_execution_states`.

### MED-02 — Unspecified Driver Dependencies & Worker `Dockerfile` Target *(Missing Design Specification)*
- **References:** `docs/PHASE_10_ARCHITECTURE_AND_DEPLOYMENT_PLAN.md` (§1), `pyproject.toml`, `Dockerfile#L23-L26`.
- **Evidence:** `pyproject.toml` lacks `asyncpg`/`psycopg`, `redis`, and `langgraph-checkpoint-postgres`; `Dockerfile` hardcodes `CMD ["uvicorn", "src.main:app", ...]` and HTTP `HEALTHCHECK` without a Worker startup command or worker health probe.
- **Remediation:** Document exact Milestone 1/3/4 dependency additions and multi-entrypoint `Dockerfile` (`web` vs `worker` commands) in `PHASE_10_RENDER_DEPLOYMENT_ARCHITECTURE.md`.

### LOW-01 — Provisional RPO / RTO Targets Missing *(Missing Design Specification)*
- **References:** `docs/PHASE_10_BACKUP_AND_DISASTER_RECOVERY.md` (§1, §3).
- **Remediation:** Define provisional targets (e.g. `RPO <= 5 minutes` via Supabase PITR, `RTO <= 30 minutes` for Render + Supabase restore) and validate during Milestone 8 DR drills.

### LOW-02 — External FinSight RAG Endpoint Contract Requires Verification *(Staging Validation Risk)*
- **References:** `docs/PHASE_10_FINSIGHT_AND_RAG_INTEGRATION_PLAN.md` (§1–§2).
- **Remediation:** Verify exact path, auth header (`Authorization` vs `X-API-Key`), and response JSON schema against `<FINSIGHT_RAG_SERVICE_URL>` before Milestone 6 implementation.

---

## 3. Architecture Decisions Assessment (`ADR-01`–`ADR-06`)

- **Approve:** `ADR-01` (Separate Render Worker), `ADR-02` (Postgres authoritative + Redis ephemeral split), `ADR-03` (Fail-closed `503` on Redis outage for locks/expensive endpoints), `ADR-05` (Mock-only `MOCK_ADAPTER` retention), `ADR-06` (Supabase Connection Pooler).
- **Approve Conditionally:** `ADR-04` (Render Key Value — verify current Render plan pricing/connection limits before Milestone 5 provisioning).

---

## 4. Prioritized Remediation Sequence & Readiness

1. **Before M1:** Resolve `HIGH-01` (worker/execution profile-read & RLS pattern), `HIGH-02` (transactional outbox / `queued` sweep), and `MED-01` (`UnitOfWork` / `SELECT ... FOR UPDATE` + fencing token).
2. **During M1–M4:** Resolve `HIGH-03` (`JsonPlusSerializer(allowed_objects=...)` + checkpoint-resume identity check) and `MED-02` (`pyproject.toml` + `Dockerfile` worker target).
3. **Before M6/M8:** Resolve `LOW-02` (RAG OpenAPI contract check) and `LOW-01` (RPO/RTO DR drill).

**Readiness Verdict:** **Ready for Milestone 1 implementation once `HIGH-01`, `HIGH-02`, `HIGH-03`, and `MED-01` design specifications are added.** No source code, tests, dependencies, migrations, or cloud resources were modified during this review.
