# Phase 9 — Reliability and Resilience Test Plan

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System  
**Scope:** Multi-Agent Coordination, Fault Injection, Concurrency, Shutdown & Recovery Boundaries

---

## 1. Multi-Agent Coordination & Orchestration Reliability

Target modules: `src/agents/nexus/orchestrator.py`, `classifier.py`, `planner.py`, `router.py`, `src/orchestration/execution_manager.py`, `graph.py`, `protocol.py`, `src/validation/`.

- **Intent & Routing Determinism:** Verify `FINN`, `SHERLOCK`, and `ATLAS` selection across single-agent and multi-agent queries; verify unauthorized routes are blocked without crashing authorized parallel branches.
- **Execution Modes:** Test parallel and sequential LangGraph execution paths, envelope `deadline_utc` expiration before and during dispatch, and `task_id`/`agent_name` duplicate-execution prevention.
- **Partial, Conflicting & Malformed Results:**
  - One sub-agent times out or raises while peer sub-agents succeed -> partial `AggregatedTaskResult` preserves attribution (`source_agents`) and limitations.
  - Conflicting currency or numeric findings -> ambiguity preserved through `ResultAggregator`.
  - Duplicate or malformed sub-agent payloads / missing `is_mock` provenance -> rejected by `OutputValidator`.
- **Cancellation & Retry Limits:** Verify `asyncio.CancelledError` propagation, bounded retries (`max_retries`), and single-orchestrator invariant (sub-agents never invoke each other).

## 2. Approval & Execution Concurrency

Target modules: `src/approvals/engine.py`, `src/execution/engine.py`, `src/execution/verifier.py`, `src/memory/task_store.py`.

- **Concurrent Decisions:** Parallel `approve` + `reject` or duplicate `approve` calls on the same `action_id` -> exactly 1 succeeds, remaining fail with `409 approval_already_decided`.
- **Concurrent Executions:** Parallel `execute_approved_action` calls on the same `action_id` -> adapter invoked at most once, identical `ExecutionOutcome` returned.
- **Lock Registry Lifecycle:** High-volume interleaved operations leave `BoundedActionLockRegistry.active_lock_count == 0` with no deadlocks or premature eviction.
- **Verification Idempotency:** Repeated `InMemoryVerificationRepository.save` with identical record succeeds; conflicting record raises `ValueError`.

## 3. External Dependency Failure & Resilience Scenarios

| Scenario | Fault Injection Method | Expected System Behavior |
|---|---|---|
| Supabase / PostgREST unavailable or HTTP 503 | `httpx.MockTransport` raising `ConnectError` / returning `503` | Fails closed on identity/data access; no silent fallback to permissive role |
| Database / HTTP request timeout | `httpx.MockTransport` raising `TimeoutException` | Bounded failure; clean error response and audit record |
| Gemini API unavailable or rate-limited (`429`) | Stubbed LLM client / transport failure | Deterministic decision/analysis fallback or structured task failure; no action authorization |
| RAG API unavailable | Stubbed RAG client / timeout | Graceful degradation or structured limitation in task result |
| Unexpected sub-agent or adapter exception | Raising `RuntimeError` inside mock adapter / sub-agent | Contained at task/execution boundary (`TaskStatus.FAILED` / `ExecutionStatus.FAILED`) |
| Audit sink offline during denial | `_BrokenAuditRepo` raising `RuntimeError` | Authoritative `403`/`409`/`410` security denial still enforced |

## 4. Shutdown & Process-Restart Limitations

- **Graceful Shutdown (`src/main.py` lifespan):** Verify `lifespan` awaits `app.state.background_tasks` cleanly on ASGI shutdown without orphaned task warnings.
- **In-Memory State Boundary (Explicit Limitation):** Because `InMemoryTaskRepository`, `InMemoryApprovalRepository`, `InMemoryExecutionRepository`, `InMemoryVerificationRepository`, `InMemoryAuditRepository`, and `app.state.active_tasks` are process-local in-memory stores, **durable recovery across process restarts is NOT claimed in Phase 9** and must be tested only after Phase 10+ PostgreSQL/Supabase persistence is implemented.
