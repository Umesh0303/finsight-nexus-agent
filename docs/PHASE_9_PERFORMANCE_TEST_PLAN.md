# Phase 9 — Performance and Load Test Plan

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System  
**Scope:** Latency, Throughput, Concurrency, Lock Contention, Event-Loop Health & Resource Leakage

> **Important Note:** All numeric targets below are **provisional engineering targets** for an in-process single-worker local Windows/Linux test environment using deterministic synthetic mocks and in-memory repositories. They must be treated as provisional until measured on the target hardware/runtime environment.

---

## 1. Benchmark Scenarios

| ID | Scenario | Endpoints / Components |
|---|---|---|
| PERF-01 | Health & readiness probes | `GET /api/v1/health`, `GET /api/v1/ready` |
| PERF-02 | JWT verification & identity/permission resolution | `SupabaseJWTVerifier`, `PermissionEngine.authorize_agent` |
| PERF-03 | Task submission & status polling | `POST /api/v1/agent/tasks`, `GET /api/v1/agent/tasks/{task_id}` |
| PERF-04 | NEXUS single-agent & multi-agent orchestration | `NexusOrchestrator.run_task` (`FINN`, `SHERLOCK`, `ATLAS` parallel/sequential) |
| PERF-05 | Decision, planning & policy evaluation pipeline | `DeterministicDecisionEngine` -> `DeterministicActionPlanner` -> `DeterministicRiskPolicyEvaluator` |
| PERF-06 | End-to-end HITL approval -> execution -> verification | `HumanInTheLoopApprovalEngine`, `ControlledActionExecutionEngine`, `DeterministicVerificationEngine` |

## 2. Metrics Collected

- **Throughput:** Requests per second (RPS) / operations per second.
- **Latency Distribution:** `p50`, `p95`, and `p99` latency (ms) via `time.perf_counter()`.
- **Reliability Under Load:** HTTP/operation error rate (%) and timeout rate (%).
- **Concurrency & Contention:** Concurrent in-flight task capacity, `BoundedActionLockRegistry` contention, and `active_lock_count == 0` post-burst.
- **Event-Loop & Resource Health:** Event-loop lag check (periodic `asyncio.sleep(0.01)` drift) and heap growth via `tracemalloc` across 500–1,000 repeated task/action cycles.

## 3. Provisional Baseline & Stress Targets

| Scenario | Baseline Concurrency | Provisional Baseline Target (`p95`) | Stress Concurrency | Provisional Stress Acceptance |
|---|---|---|---|---|
| PERF-01 (`/health`, `/ready`) | 20 concurrent | `p95 < 15 ms`, 0% error | 100 concurrent | `p95 < 50 ms`, 0% error |
| PERF-02 (Auth + Permission) | 20 concurrent | `p95 < 25 ms`, 0% error | 100 concurrent | `p95 < 75 ms`, 0% error |
| PERF-03 / PERF-04 (NEXUS + Sub-Agents) | 10 concurrent | `p95 < 100 ms`, 0% error | 50 concurrent | `p95 < 300 ms`, < 1% timeout |
| PERF-05 / PERF-06 (Approval -> Execute -> Verify) | 10 concurrent | `p95 < 60 ms`, 0% error | 50 concurrent | `p95 < 200 ms`, `active_lock_count == 0` |
| Sustained Memory / Leak Check (500 cycles) | Sequential + Burst | Bounded memory delta, 0 leaked locks | 1,000 cycles | No monotonic lock/task growth |

## 4. Execution Method

- **In-Process Async Benchmarks:** `pytest` + `asyncio.gather` + `httpx.AsyncClient(ASGITransport)` for deterministic CI-safe regression benchmarks.
- **Optional External Load Driver (Step 6):** `locust` or `k6` against a local single-worker `uvicorn` instance using synthetic JWTs and mock adapters (never against production or live customer data).
