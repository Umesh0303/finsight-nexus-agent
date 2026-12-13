# Phase 9 Step 6 — Performance and Load Test Report

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System  
**Scope:** Deterministic in-process latency, throughput, event-loop lag, `tracemalloc` memory growth, and lock cleanup  
**Test Module:** `tests/phase9/performance/test_performance_benchmarks.py`

---

## 1. Environment & Tooling Note

- Executed in-process on Windows Python 3.12+ using `pytest`, `pytest-asyncio`, `httpx.AsyncClient(ASGITransport)`, `time.perf_counter()`, and `tracemalloc`.
- External load tools (`locust`, `k6`) are not installed in `.venv` (`pyproject.toml` was kept unchanged); multi-worker network-socket load testing remains a staging prerequisite.

## 2. Measured Baseline Results (Observed Output)

1. **API Health & Readiness (`n=100` concurrent ASGI requests):**
   - Throughput: `343.21` RPS
   - Latency: `p50 = 260.924 ms`, `p95 = 266.928 ms`, `p99 = 269.062 ms`
   - Error / Timeout Rate: `0%` (`err=0`)
2. **Individual Sub-Agents & NEXUS Multi-Agent Orchestration (`n=15` concurrent runs):**
   - Individual Agent Latency: `FINN = 0.075 ms`, `SHERLOCK = 0.041 ms`, `ATLAS = 0.965 ms`
   - NEXUS Multi-Agent Orchestration (`n=15`): `p50 = 104.772 ms`, `p95 = 114.271 ms`, `p99 = 125.865 ms`
   - Max Event-Loop Lag (`10 ms` probe): `23.832 ms`
3. **End-to-End Approval -> Execution -> Verification (`cycles=100`):**
   - Throughput: `107.19` full action cycles/sec
   - Latency: `mean = 9.325 ms`, `p50 = 8.553 ms`, `p95 = 13.589 ms`, `p99 = 16.392 ms`
   - `tracemalloc` Heap Delta (100 cycles): `+2,262.45 KB` (reflects append-only in-memory approval, execution, verification, and audit stores)
   - Lock Cleanup: `app_engine.active_lock_count == 0`, `exec_engine.active_lock_count == 0`

## 3. Verification

- **Pytest (`.venv\Scripts\pytest.exe -s -q tests/phase9/performance`):** `3 passed, 1 warning in 1.58s`
