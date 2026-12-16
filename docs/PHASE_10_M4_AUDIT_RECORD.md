# Phase 10 M4 Audit Record - Worker and Durable LangGraph

**Status:** **BLOCKED / NOT STARTED**
**Evidence date:** 2026-12-14

## Evidence reviewed

Task submission currently dispatches work using `asyncio.create_task` in the
web process. The graph compiler defaults to LangGraph `MemorySaver`. The
Dockerfile starts only Uvicorn; no dedicated worker entrypoint or durable
PostgreSQL checkpointer was found.

## Open risks

- In-flight tasks may be lost on web process restart or deployment.
- Graph state is not durable across process restarts.
- Checkpoint serialization allowlisting and live identity revalidation are
  not implemented/evidenced.
- No worker crash-recovery, lease-reclaim, or graceful-shutdown test exists.

## Exit gate

**BLOCKED.** Requires M2/M3 prerequisites, a durable outbox/dispatch design,
separate worker, approved checkpoint persistence and state minimization,
resume-time authorization, and restart/reclaim tests.
