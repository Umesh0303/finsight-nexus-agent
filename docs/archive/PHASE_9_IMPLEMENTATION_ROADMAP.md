# Phase 9 — Implementation Roadmap

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System  
**Baseline Commit:** `54cf866dee7274fb350cab4aa50afdcf1cc91ea6`  
**Mode:** Planning Only (Step 1)

---

## Step 1: Architecture, Test Strategy and Implementation Roadmap (Current Step)
- **Scope:** Inspect codebase, identify test gaps, and define security, reliability, resilience, and performance test plans.
- **Deliverables:** `PHASE_9_ARCHITECTURE_AND_TEST_STRATEGY.md`, `PHASE_9_SECURITY_TEST_MATRIX.md`, `PHASE_9_RELIABILITY_AND_RESILIENCE_TEST_PLAN.md`, `PHASE_9_PERFORMANCE_TEST_PLAN.md`, `PHASE_9_IMPLEMENTATION_ROADMAP.md`.
- **Acceptance Criteria:** All 5 planning documents grounded in actual modules/dependencies; zero source/test/dependency changes.

## Step 2: Security Test Suite
- **Scope:** Implement `tests/phase9/test_security_suite.py` covering `SEC-01` through `SEC-20` (JWT validation, role escalation, PermissionEngine bypass, PII masking, prompt injection, oversized/extra inputs, log secret redaction, Tier 3 & mock-only enforcement).
- **Expected Behavior & Acceptance Criteria:** 100% fail-closed on unauthorized/tampered inputs; zero secret leakage; Ruff, Mypy, Pytest pass.
- **Test Commands:** `.venv\Scripts\pytest.exe -q tests/phase9/test_security_suite.py`
- **Dependencies:** Step 1 approval.
- **Risks:** Rate-limiting middleware (`SEC-13`) is not yet implemented in `src/api/middleware.py`; Step 2 will test current behavior and flag whether rate-limiting middleware should be added before production.

## Step 3: Multi-Agent Reliability Tests
- **Scope:** Implement `tests/phase9/test_multi_agent_reliability.py` covering `NEXUS` + `FINN` + `SHERLOCK` + `ATLAS` routing, parallel/sequential execution, timeouts, partial/conflicting/duplicate/malformed outputs, cancellation, and retry bounds.
- **Acceptance Criteria:** NEXUS remains sole orchestrator; partial failures preserve attribution; invalid/unprovenanced outputs fail closed.
- **Test Commands:** `.venv\Scripts\pytest.exe -q tests/phase9/test_multi_agent_reliability.py`
- **Dependencies:** Step 2.

## Step 4: Approval and Execution Concurrency Tests
- **Scope:** Implement `tests/phase9/test_approval_execution_concurrency.py` covering parallel approval races, parallel execution idempotency, requester/permission changes between approval and execution, verification/audit failure handling, and `BoundedActionLockRegistry` cleanup.
- **Acceptance Criteria:** Exactly 1 winner per decision race, <= 1 adapter call per action, `active_lock_count == 0` post-stress.
- **Test Commands:** `.venv\Scripts\pytest.exe -q tests/phase9/test_approval_execution_concurrency.py`
- **Dependencies:** Step 3.

## Step 5: Resilience and Failure Recovery Tests
- **Scope:** Implement `tests/phase9/test_resilience_and_recovery.py` using `httpx.MockTransport` and fault-injecting stubs for Supabase/PostgREST outages, DB/network timeouts, simulated Gemini/RAG 429/503 failures, unexpected exceptions, and FastAPI `lifespan` shutdown draining.
- **Acceptance Criteria:** Clean fail-closed behavior, bounded retries, clean shutdown; explicitly documents in-memory non-durability across process restarts.
- **Test Commands:** `.venv\Scripts\pytest.exe -q tests/phase9/test_resilience_and_recovery.py`
- **Dependencies:** Step 4.

## Step 6: Performance and Load Testing
- **Scope:** Implement `tests/phase9/test_performance_benchmarks.py` measuring RPS, `p50`/`p95`/`p99` latency, error/timeout rates, event-loop drift, and `tracemalloc` memory growth across `PERF-01`–`PERF-06`.
- **Acceptance Criteria:** Provisional targets met or variances documented with bottleneck analysis; `active_lock_count == 0`.
- **Test Commands:** `.venv\Scripts\pytest.exe -q tests/phase9/test_performance_benchmarks.py`
- **Dependencies:** Step 5.

## Step 7: Final Independent Security and Reliability Audit
- **Scope:** Read-only audit of all Phase 9 test suites, coverage, and findings, plus full `.venv\Scripts\ruff.exe check src tests`, `.venv\Scripts\mypy.exe src`, and `.venv\Scripts\pytest.exe -q`.
- **Deliverables:** `docs/PHASE_9_INDEPENDENT_AUDIT_REPORT.md`.
- **Dependencies:** Step 6.

## Step 8: Final Readiness Report and Commit Preparation
- **Scope:** Pre-commit review, readiness summary (explicitly noting in-memory & mock-only boundaries prior to Phase 10 DB/integration), and authorized local commit.
- **Deliverables:** `docs/PHASE_9_FINAL_READINESS_AND_PRE_COMMIT_REPORT.md`.
- **Dependencies:** Step 7 `APPROVED` verdict.
