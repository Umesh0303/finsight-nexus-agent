# Phase 10 — Render Deployment Architecture

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Scope:** Render service topology, worker separation, scaling, health checks, and rollback

---

## 1. Is a Separate Background Worker Required?

**Yes — required for staging/production durability.** Currently `src/api/v1/tasks.py` runs `_execute_task_in_background` via `asyncio.create_task` inside the web process (`app.state.background_tasks`, `app.state.active_tasks`), which ties task survival to a single web process and does not coordinate across multiple web workers. Separating a **Render Background Worker** ensures:
- Zero lost tasks during web rolling deploys or autoscaling.
- Independent scaling of HTTP ingress (FastAPI Web) vs LangGraph/LLM execution (Worker).
- Clean distributed cancellation via `agent_system.task_execution_states` + Redis pub/sub/lease.

---

## 2. Recommended Render Service Topology

```mermaid
flowchart LR
    Edge["Render TLS & Load Balancer"] --> Web1["Web Service: FastAPI (Uvicorn)"]
    Edge --> Web2["Web Service: FastAPI (scaled)"]
    Web1 & Web2 <--> Redis["Render Key Value (Managed Redis)"]
    Web1 & Web2 <--> PG["Supabase PostgreSQL (agent_system)"]
    Worker1["Background Worker: NEXUS Runner"] <--> Redis
    Worker1 <--> PG
    Worker1 -->|HTTPS| Gemini["Google Gemini API"]
    Worker1 -->|HTTPS| RAG["FinSight RAG API"]
```

---

## 3. Service Responsibilities & Lifecycle

- **Planned Runtime Dependencies & Process Split (`MED-02`, Documentation-Only):**
  - Future Milestone 1–4 `pyproject.toml` additions: `psycopg[binary]>=3.2.0,<4.0.0` (PostgreSQL async driver + pool), `redis>=5.2.0,<6.0.0` (async Redis client), `langgraph-checkpoint-postgres>=2.0.0,<3.0.0`.
  - Shared Docker image (`Dockerfile`) with explicit Render service start commands:
    - **Web Service:** `uvicorn src.main:app --host 0.0.0.0 --port 8000` (probed via `/api/v1/health` and `/api/v1/ready`).
    - **Background Worker:** `python -m src.worker.main` (writes periodic heartbeats to `agent_system.task_execution_states` / optional internal health endpoint; handles `SIGTERM` with 25s drain).
- **Startup Ordering:** Managed Redis & Supabase PostgreSQL reachable -> Worker starts and subscribes to `nexus:{env}:queue:tasks` -> Web starts, passes `/api/v1/health` (liveness) and `/api/v1/ready` (verifies DB, Redis, and JWKS readiness).
- **Connection Management & Shared Supabase Limits:** Web and Worker each maintain bounded async pools (`psycopg_pool.AsyncConnectionPool`, `prepare_threshold=None`, `min_size=1`/`max_size=10` per instance, `redis.asyncio` `max_connections=20`) routed through the **shared FinSight AI Supabase Supavisor Transaction Pooler (`port 6543`)**. Because FinSight AI (`public`) and NEXUS (`agent_system`) share the same Supabase PostgreSQL instance, logical schema separation does **not** provide CPU, memory, IOPS, storage, or connection-pool isolation; total pooled connections across FinSight + NEXUS Web + NEXUS Worker must stay within the active Supabase plan's pooler limits.
- **Graceful Shutdown & Timeouts:** Web drains in-flight HTTP requests; Worker catches `SIGTERM`, stops dequeuing new tasks, awaits active LangGraph checkpoints up to `WORKER_SHUTDOWN_GRACE_SECONDS` (e.g. `25s`), and releases Redis locks cleanly.
- **Scaling & Rollback:** Web scales horizontally once `RedisRateLimiter` + PostgreSQL repositories are active; Worker scales by queue depth. Rollback uses Render instant deploy rollback to previous immutable Docker digest (compatible with forward-only DB migrations).
- **Pricing Note:** Exact Render plan costs depend on chosen instance tiers and must be verified against Render's current pricing before provisioning.
