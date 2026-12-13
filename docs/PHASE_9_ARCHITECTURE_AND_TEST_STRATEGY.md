# Phase 9 — Architecture, Test Strategy and Tooling Plan

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System  
**Baseline Commit:** `54cf866dee7274fb350cab4aa50afdcf1cc91ea6` (`Phase 8 Steps 5-8 complete - Approval, Execution and Verification`)  
**Phase Status:** Step 1 — Planning Only (No source, test, dependency, or migration changes)

---

## 1. System Architecture Under Test

Phase 9 validates the complete single-orchestrator multi-agent system before any production integration or deployment:

- **API & Middleware (`src/main.py`, `src/api/middleware.py`, `src/api/exceptions.py`, `src/api/dependencies.py`):**
  - `CorrelationIdMiddleware`, CORS policy, structured exception handlers, and FastAPI lifespan background-task draining (`app.state.background_tasks`).
  - Versioned routes under `/api/v1`: `health.py` (`/health`, `/ready`), `tasks.py` (`/agent/tasks`), `actions.py` (`/agent/tasks/{task_id}/actions`, `/agent/actions/{action_id}`, `/approve`, `/reject`, `/cancel`, `/execute`), and `audit.py`.
- **Identity, Permissions & Data Access (`src/identity/`, `src/permissions/`, `src/data_access/`, `src/tools/`, `src/audit/`):**
  - `SupabaseJWTVerifier`, `IdentityService`, `PermissionEngine`, `ApprovedToolGateway`, `SupabasePostgRESTRepository`, `SupabaseProfileStore`, `AuditService`, and `sanitize_audit_metadata`.
- **Orchestration & Agents (`src/agents/nexus/`, `src/agents/finn/`, `src/agents/sherlock/`, `src/agents/atlas/`, `src/orchestration/`, `src/validation/`):**
  - `NexusOrchestrator` (sole orchestrator), `IntentClassifier`, `TaskPlanner`, `AgentRouter`, `ExecutionManager`, LangGraph state graph, `OutputNormalizer`, `OutputValidator`, `ResultAggregator`.
- **Phase 8 Decision, Policy, Approval, Execution & Verification (`src/approvals/`, `src/execution/`):**
  - `DeterministicDecisionEngine`, `DeterministicActionPlanner`, `DeterministicRiskPolicyEvaluator`, `HumanInTheLoopApprovalEngine`, `ControlledActionExecutionEngine`, `AllowlistedAdapterRegistry`, `DeterministicVerificationEngine`, and `BoundedActionLockRegistry`.

---

## 2. Identified Test Gaps

Inspection of `pyproject.toml`, `src/`, and `tests/` (currently 264 passing tests) reveals the following Phase 9 gaps:

1. **Adversarial API & Input Fuzzing:** Limited coverage for oversized payloads, deeply nested JSON, malformed `X-Correlation-ID` headers, and rate-limiting / abuse scenarios (note: `src/api/middleware.py` currently has `CorrelationIdMiddleware` only, with no HTTP rate-limiter implemented yet).
2. **End-to-End Multi-Agent Fault Injection:** Need systematic tests combining `NEXUS` + `FINN` + `SHERLOCK` + `ATLAS` under partial failures, timeouts, cancellation propagation, duplicate/conflicting agent outputs, and missing mock/provenance markers.
3. **Resilience to External Dependency Failures:** `SupabasePostgRESTRepository` / `SupabaseProfileStore` timeouts and HTTP 5xx/429 responses, simulated Gemini API / RAG API unavailability or rate limits, and FastAPI `lifespan` graceful shutdown under in-flight background tasks.
4. **Concurrency & Lock-Contention Stress:** High-concurrency approval/execution races, idempotency collisions under parallel load, and `BoundedActionLockRegistry` memory/cleanup verification under sustained load.
5. **Performance & Resource Profiling:** No baseline measurements yet for RPS, `p50`/`p95`/`p99` latency, CPU/memory (`tracemalloc`), or event-loop blocking.

---

## 3. Test Architecture & Tooling Evaluation

### 3.1 Existing Toolchain (Installed in `pyproject.toml`)
- **`pytest` + `pytest-asyncio` (`asyncio_mode = "auto"`):** Primary async unit, integration, concurrency, and resilience test runner.
- **`httpx` (`ASGITransport` / `MockTransport`):** In-process ASGI HTTP testing and deterministic transport-level fault injection for Supabase/PostgREST, Gemini, and RAG HTTP calls.
- **`ruff` & `mypy --strict`:** Static lint, security rule checks (`S` bandit-style rules), and strict type safety across `src` and `tests`.

### 3.2 Candidate Additional Tools (Evaluate Before Adoption; Not Installed Yet)
- **`coverage` / `pytest-cov`:** Recommended for measuring branch coverage across `src/identity`, `src/permissions`, `src/approvals`, `src/execution`, and `src/agents/nexus`.
- **`hypothesis`:** Useful for property-based fuzzing of canonical payload hashing, transaction normalizers, and API input schemas.
- **`locust` or `k6` (or pure-Python `asyncio` + `httpx` harness):** Pure-Python `asyncio` + `httpx` benchmarks run inside `pytest` with zero new dependencies; `locust` or `k6` can be used externally against a local Uvicorn process if multi-process HTTP load generation is needed in Step 6.

---

## 4. Test Isolation, Reproducibility & Safety Boundaries

- **Deterministic Fixtures:** All Phase 9 tests must use synthetic identities, synthetic customer/transaction fixtures, fixed `datetime(..., tzinfo=UTC)` clocks where applicable, and `httpx.MockTransport` or in-memory stubs.
- **No Live External Calls:** Never connect to live Supabase customer data, live Gemini/RAG endpoints, or real financial accounts.
- **Mock-Only Execution Preserved:** All Phase 8 action execution tests must maintain `is_mock=True` and `ExecutionMode.MOCK_ADAPTER`; Tier 3 actions must remain permanently unsupported.
- **State Isolation:** Each test instantiates fresh `create_app()` / repository instances so in-memory state (`InMemoryTaskRepository`, `InMemoryApprovalRepository`, `InMemoryExecutionRepository`, `InMemoryVerificationRepository`, `InMemoryAuditRepository`) never leaks across tests.
