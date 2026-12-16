# Phase 10 — System Architecture

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Scope:** End-to-end 15-layer architecture, Mermaid topology, and complete request lifecycle

---

## 1. Fifteen Architecture Layers

1. **API Gateway & HTTP Middleware (`src/main.py`, `src/api/middleware.py`, `src/api/rate_limit.py`, `src/api/exceptions.py`):** TLS termination at Render, CORS allowlist, `CorrelationIdMiddleware`, Redis-backed `RateLimitMiddleware`, and sanitized `ErrorResponse` handlers.
2. **Authentication & Identity Resolution (`src/identity/jwt_verifier.py`, `src/identity/resolver.py`):** Cryptographic Supabase JWKS/JWT verification (`ES256`/`RS256`/`HS256`) + server-side `public.profiles` lookup via `SupabaseProfileStore` producing immutable `IdentityContext`.
3. **Permission & Customer Scope Control (`src/permissions/controller.py`, `src/tools/gateway.py`):** Fail-closed `PermissionEngine` + `ROLE_AGENT_SCOPE_MATRIX` + `ApprovedToolGateway` enforcing customer isolation and field-level PII masking (`project_and_mask_records`).
4. **NEXUS Orchestration (`src/agents/nexus/orchestrator.py`, `src/orchestration/graph.py`, `execution_manager.py`):** Sole LangGraph `StateGraph` orchestrator using `AsyncPostgresSaver` checkpoints, `IntentClassifier`, `TaskPlanner`, and `AgentRouter`.
5. **Sub-Agents (`src/agents/finn/`, `src/agents/sherlock/`, `src/agents/atlas/`):** Domain analyzers/detectors executing strictly via NEXUS `AgentRequestEnvelope` / `AgentResponseEnvelope` and `ApprovedToolGateway`.
6. **Decision Engine (`src/agents/nexus/decision_engine.py`):** Deterministic rule evaluation over validated `AggregatedTaskResult` (LLM never authorizes actions).
7. **Action Planner (`src/agents/nexus/action_planner.py`):** Maps `ACTION_JUSTIFIED` decisions to strict `extra="forbid"` `ActionProposal` contracts with canonical SHA-256 `payload_hash`.
8. **Risk & Policy Evaluator (`src/approvals/risk_policy_evaluator.py`, `catalog.py`):** Enforces 5-action allowlist, Tier 3 hard lockout, role-scope isolation, and TTLs (24h/12h/4h).
9. **Human-in-the-Loop Approval Engine (`src/approvals/engine.py`):** Enforces SoD (no self-approval), atomic PostgreSQL state transitions (`PENDING_APPROVAL` -> `APPROVED`/`REJECTED`/`EXPIRED`/`CANCELLED`), and replay protection.
10. **Controlled Action Execution Engine (`src/execution/engine.py`, `adapters.py`):** Revalidates live `IdentityContext`, `PermissionEngine`, `payload_hash`, and TTL; executes `MOCK_ADAPTER` (`is_mock=True`) under distributed lock + DB idempotency.
11. **Verification Engine (`src/execution/verifier.py`):** Independently verifies mock provenance, hash/resource integrity, and output structure; persists immutable `VerificationRecord`.
12. **Persistent Repository Layer (`agent_system` schema):** PostgreSQL implementations of `TaskRepository`, `ApprovalRepository`, `ExecutionRepository`, `VerificationRepository`, and `AuditRepository`.
13. **Redis Coordination & Rate Limiting:** Sliding-window HTTP rate limiter, short-lived distributed locks, and worker job-queue signaling.
14. **Audit & Observability (`src/audit/`, `src/config/logging.py`):** Structured JSON `structlog` with correlation IDs, Prometheus/OTel-ready metrics, and append-only `agent_system.audit_logs`.
15. **External Integrations:** Authenticated HTTPS clients to Google Gemini, Supabase Auth/PostgreSQL, FinSight Core API, and FinSight RAG API (`<FINSIGHT_RAG_SERVICE_URL>`).

---

## 2. System Architecture Diagram

```mermaid
flowchart TB
    Client["FinSight Frontend / API Client"] -->|HTTPS + Bearer JWT| RenderLB["Render TLS Edge"]
    RenderLB --> Web["FastAPI Web Service (Middleware + Rate Limit + Auth)"]
    Web -->|Enqueue Task ID| Redis["Managed Redis (Rate Limit / Locks / Queue)"]
    Web -->|Read/Write Authoritative State| PG["Supabase PostgreSQL (agent_system + public.profiles)"]
    Worker["Render Background Worker"] -->|Dequeue & Lock| Redis
    Worker -->|Checkpoints & State| PG
    Worker -->|NEXUS LangGraph| NEXUS["NEXUS Orchestrator"]
    NEXUS --> FINN["FINN"]
    NEXUS --> SHERLOCK["SHERLOCK"]
    NEXUS --> ATLAS["ATLAS"]
    NEXUS --> Phase8["Decision -> Planner -> Policy -> Approval -> Execution -> Verifier"]
    FINN & SHERLOCK & ATLAS -->|ApprovedToolGateway| PG
    Worker -->|HTTPS| Gemini["Google Gemini API"]
    Worker -->|HTTPS + Service Auth| RAG["FinSight RAG API"]
```

---

## 3. End-to-End Request Lifecycle

1. **Ingress & Rate Limit:** Client sends `POST /api/v1/agent/tasks` with Bearer JWT; `CorrelationIdMiddleware` assigns `X-Correlation-ID`; `RateLimitMiddleware` checks Redis sliding-window tier limit (`429` if exceeded).
2. **Auth & Identity:** `get_identity_context` verifies JWT signature/exp/iss/aud via JWKS, queries `public.profiles` (`account_status='active'`), and builds immutable `IdentityContext`.
3. **Task Enqueue (Transactional Outbox):** `submit_agent_task` atomically persists `TaskRecord(status='queued')` in `agent_system.agent_tasks` and a `pending` row in `agent_system.task_outbox` (enforcing user-scoped `idempotency_key` fingerprint), writes `TASK_SUBMITTED` audit event, signals Redis queue (backed by the outbox relay/sweep), and returns `202 Accepted`.
4. **Worker Orchestration:** Render Worker pops `task_id`, acquires short-lived Redis lease, runs `NexusOrchestrator.run_task` with LangGraph `AsyncPostgresSaver`, invokes authorized `FINN`/`SHERLOCK`/`ATLAS` envelopes, validates/aggregates outputs, and updates `agent_system.agent_tasks`.
5. **Decision, Planning & HITL Queueing:** `evaluate_and_plan_action` runs `DeterministicDecisionEngine` -> `DeterministicActionPlanner` -> `DeterministicRiskPolicyEvaluator`, creating a `PENDING_APPROVAL` record in `agent_system.approval_requests` (never auto-executing).
6. **Separate Approval & Execution:** An authorized distinct human calls `POST /api/v1/agent/actions/{action_id}/approve` (`APPROVED`). Later, an authorized caller invokes `POST /api/v1/agent/actions/{action_id}/execute`, which revalidates live identity, permissions, TTL, and `payload_hash`, executes `MOCK_ADAPTER`, runs `DeterministicVerificationEngine.verify_and_record`, and persists `ExecutionOutcome` + `VerificationRecord` + `AuditEvent`.
