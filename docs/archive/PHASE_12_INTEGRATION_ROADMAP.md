# Phase 12 — Dependency-Aware Live Integration Roadmap

**Constraint:** Planning only. No milestone may begin implementation without explicit owner authorization and satisfied upstream gates.

---

## Integration Sequence & Dependencies

```text
[Gate 0: Live Auth Smoke + M1 Backup/Migration]
        │
        ▼
[M1: Postgres Persistence Verification] ──► [M2: Least-Privilege DB Role, RLS & Profile RPC]
                                                    │
                    ┌───────────────────────────────┴───────────────────────────────┐
                    ▼                                                               ▼
        [M3: Redis Coordination]                                        [M6: FinSight RAG & Gemini Clients]
                    │                                                               │
                    └───────────────────────────────┬───────────────────────────────┘
                                                    ▼
                                [M4: Standalone Worker & AsyncPostgresSaver]
                                                    │
                                                    ▼
                                [M5: Render Multi-Service Staging Infrastructure]
                                                    │
                                                    ▼
                                [M7/M8: Staging Deployment & End-to-End Validation]
```

---

## Milestone Breakdown

### Stage 0 — Immediate Owner Verification Gates
- **Actions:** Verify genuine Supabase JWT + `public.profiles` lookup via Swagger (`/docs`); complete M1 backup/hash/restore and collision check; configure isolated `NEXUS_TEST_DATABASE_URL`.
- **Exit Criteria:** Live Swagger auth returns expected status/role; all 3 skipped Postgres tests pass against isolated test DB.

### Milestone 1 & 2 — PostgreSQL Persistence, Least-Privilege Role & RLS
- **Scope:** Apply `migrations/0001_milestone1_agent_system_core.sql` (after owner gate), create least-privilege runtime DB role (non-`postgres`), implement `read_user_profile_status` RPC, customer-scope binding, and RLS policies.
- **Files:** `migrations/`, `src/data_access/db.py`, `src/data_access/postgres_repos.py`, `src/identity/resolver.py`.

### Milestone 3 — Redis Coordination
- **Scope:** Add `redis` dependency, implement distributed sliding-window rate limiter (`src/api/rate_limit.py` replacement/adapter) and distributed cancellation/lock coordination with fail-closed behavior on protected routes when Redis is unavailable.
- **Files:** `pyproject.toml`, `src/config/settings.py`, `src/api/rate_limit.py`, `src/main.py`.

### Milestone 4 — Standalone Worker & Durable LangGraph Checkpointing
- **Scope:** Create standalone worker entrypoint (`src/worker.py`), replace in-process `asyncio.create_task` dispatch with durable outbox/worker consumption when `PERSISTENCE_BACKEND=postgres`, integrate `AsyncPostgresSaver` with explicit `JsonPlusSerializer` allowlist, and enforce server-side identity revalidation before resuming or executing claimed tasks.
- **Files:** `src/orchestration/graph.py`, `src/api/v1/tasks.py`, `src/data_access/postgres_repos.py`, new `src/worker.py`.

### Milestone 5 — Render Multi-Service Infrastructure
- **Scope:** Define `render.yaml` (FastAPI Web Service, separate Background Worker, Render Key Value Redis), configure non-root containers, health/readiness probes, and secret injection (`_env_file=None`).
- **Files:** `Dockerfile`, new `render.yaml`.

### Milestone 6 — Gemini & FinSight RAG Clients
- **Scope:** Implement `GeminiLLMClient` (`google-genai`) with strict timeouts, retries, structured-output Pydantic validation, prompt-injection guards, and log redaction; implement `FinSightRAGClient` targeting `<FINSIGHT_RAG_SERVICE_URL>/api/v1/chat` with user-JWT forwarding, customer-scope enforcement, and provenance validation.
- **Files:** `pyproject.toml`, `src/integrations/` (new concrete clients), `src/agents/finn/`, `src/agents/nexus/`.

### Milestone 7 & 8 — Staging Deployment & Validation
- **Scope:** Deploy to staging, run live auth rotation, worker crash/reclaim, Redis outage fail-closed, FinSight RAG scope isolation, and load tests.
