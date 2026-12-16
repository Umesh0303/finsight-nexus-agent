# Phase 10 — Implementation Roadmap (Milestones 1–9)

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Mode:** Planning Only (Sequential execution pending user approval)

---

| Milestone | Objectives | Key Modules Changed / Added | Tests & Acceptance Criteria | Rollback & Approval Gate |
|---|---|---|---|---|
| **M1: Persistent Repository Interfaces & Postgres Impl** | Implement `Postgres*Repository` classes matching existing Protocols + `UnitOfWork` (`SELECT ... FOR UPDATE`, fencing tokens) & `0001_milestone1_agent_system_core.sql` | `src/data_access/db.py`, `postgres_repos.py`, `test_safety.py`, `migrations/0001_milestone1_agent_system_core.sql` | Protocol parity, test-safety & SQL transaction/idempotency tests pass | `persistence_backend="memory"` toggle in dev/test; **Code review** |
| **M2: Shared Supabase `agent_system` RLS, Roles & Profile RPC** | Apply `agent_system` DDL (`0001`), least-privilege `nexus_api_role`/`nexus_worker_role`, RLS policies, and `read_user_profile_status` RPC on shared FinSight Supabase (`public` untouched) | New `migrations/0002_*.sql`; update `src/data_access/` for role claims | Destructive tests run **only** on isolated `NEXUS_TEST_DATABASE_URL`; RLS cross-user denial verified | Backup/export `pg_dump --schema=agent_system` + `PERSISTENCE_BACKEND="memory"`; **DB approval** |
| **M3: Redis Integration & Distributed Coordination** | Add `RedisRateLimiter`, Lua fencing-token locks, and outbox-backed task queue | New `src/api/redis_client.py`; update `src/api/rate_limit.py`, `src/approvals/engine.py`, `src/execution/engine.py` | Multi-worker rate limit & Lua lock ownership tests; fail-closed outage test | Fallback to single-worker mode; **Code review** |
| **M4: Background Worker & Durable LangGraph** | Separate Render Worker + `AsyncPostgresSaver` (`JsonPlusSerializer` allowlist + live profile revalidation on resume) | New `src/worker/main.py`; update `src/orchestration/graph.py`, `src/api/v1/tasks.py` | Serialization round-trip, crash-recovery & lease-reclaim tests; graceful `SIGTERM` drain | Revert task dispatch flag; **Code review** |
| **M5: Render Infrastructure & Env Config** | Define `render.yaml` (Web, Worker, Key Value) & secret groups | New `render.yaml`, updated `Dockerfile` / `pyproject.toml` | Container build + local compose smoke test passes | Delete/pause Render staging services; **Infra approval** |
| **M6: Authenticated FinSight & RAG Integration** | Add typed HTTPS clients for FinSight Core & RAG (`<FINSIGHT_RAG_SERVICE_HOST>`) | New `src/integrations/rag_client.py`, `finsight_client.py` | `MockTransport` + staging contract tests; zero permission bypass | Feature-flag disable external RAG; **Security review** |
| **M7: Staging Deployment** | Deploy Web + Worker + Redis to Render Staging | Staging env config only | `/health`, `/ready`, E2E mock task/approval/execution smoke tests pass | Render rollback to prior digest; **Staging gate** |
| **M8: Staging Security & Reliability Validation** | Run socket load tests (`locust`/`k6`), JWKS rotation, failover & PITR drill | Load scripts in `tests/load/` | Targets met; 0 High/Critical findings in staging audit | Hold production promotion; **Security audit gate** |
| **M9: Production-Readiness Review** | Final go/no-go review before any production deploy | Readiness sign-off docs | All M1–M8 gates signed; PITR & monitoring active | N/A (Pre-launch gate); **Explicit User Approval** |
