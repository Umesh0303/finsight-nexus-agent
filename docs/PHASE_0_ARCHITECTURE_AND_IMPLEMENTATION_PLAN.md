# FinSight AI — Multi-Agent System (NEXUS)
## Phase 0: Architecture, Technical Planning & Development Roadmap

**Document Status:** Phase 0 — Architecture & Planning (Pre-Implementation)  
**Target System:** FinSight AI Multi-Agent Intelligence Service (Independent Service)  
**Core Agents:** NEXUS (Orchestrator), FINN (Financial Intelligence), SHERLOCK (Fraud Detection & Investigation), ATLAS (Business Intelligence & Analytics)

---

## 1. Project Overview

### 1.1 Purpose
The **FinSight AI Multi-Agent System** is an independent, production-oriented, security-first backend service designed to augment the existing **FinSight AI — AI-Powered Financial Customer Insights & Recommendation Platform** with collaborative, autonomous multi-agent intelligence.

Rather than embedding LLM orchestration directly into the existing FinSight AI monolith, this system is built, tested, and deployed as a **standalone service** that:
- Accepts natural-language analytical, investigative, and operational requests from authorized FinSight AI dashboards.
- Decomposes complex requests into structured, permission-checked tasks.
- Coordinates specialized agents (**FINN**, **SHERLOCK**, **ATLAS**) sequentially or in parallel under the supervision of **NEXUS**.
- Enforces strict, centralized, server-side customer data permissions via a **Permission & Identity Control Layer**.
- Validates, aggregates, and cross-checks findings before planning actions.
- Requires explicit **Human-in-the-Loop (HITL)** approval for sensitive or state-changing actions.
- Executes approved actions safely, verifies outcomes, and records an immutable audit trail.

### 1.2 Architectural Boundaries
- **Independent Repository & Runtime:** Developed in its own workspace, with its own dependencies, environment configuration, CI/CD pipeline, and versioned REST API (`/api/v1/...`).
- **Zero Modification to Existing FinSight AI:** During Phases 0–10, the existing FinSight AI codebase and production datasets are not modified. Integration occurs only in Phase 11 via authenticated, versioned APIs.
- **No Duplication of Datasets or RAG:** Existing financial data remains in Supabase PostgreSQL; existing vector search/RAG remains in the FinSight AI RAG service, accessed via authenticated API clients.

---

## 2. Final Agent Architecture

The system consists of **exactly four agents**—one autonomous orchestrator and three specialized sub-agents. No additional agents (such as a Customer Advisor Agent) are permitted.

```
                   +-----------------------------------+
                   |     Authorized Dashboards         |
                   | (Admin | Risk & Fraud | Analyst)  |
                   +-----------------+-----------------+
                                     |
                                     v
                   +-----------------------------------+
                   |  Auth, Role & Request Gateway     |
                   +-----------------+-----------------+
                                     |
                                     v
                   +-----------------------------------+
                   |              NEXUS                |
                   |  Autonomous Orchestrator Agent    |
                   | (Intent, Plan, Route, Aggregate,  |
                   |  Validate, Action Plan, HITL)     |
                   +--+--------------+--------------+--+
                      |              |              |
          +-----------+              |              +-----------+
          v                          v                          v
+-------------------+      +-------------------+      +-------------------+
|       FINN        |      |     SHERLOCK      |      |       ATLAS       |
|     Financial     |      |  Fraud Detection  |      |     Business      |
|   Intelligence    |      |  & Investigation  |      |   Intelligence    |
+---------+---------+      +---------+---------+      +---------+---------+
          |                          |                          |
          +--------------------------+--------------------------+
                                     |
                                     v
                   +-----------------------------------+
                   | Permission & Identity Control     |
                   | Layer (RBAC, Scope, Field Filter, |
                   | Approved Tools, RLS, Audit Log)   |
                   +-----------------+-----------------+
                                     |
             +-----------------------+-----------------------+
             v                                               v
+-------------------------+                     +-------------------------+
|  Supabase PostgreSQL    |                     |  Existing FinSight AI   |
|  (RLS + Agent State)    |                     |  RAG & Core APIs        |
+-------------------------+                     +-------------------------+
```

### 2.1 Main Agent: NEXUS (Autonomous Orchestrator)
- **Role:** Central coordinator, planner, aggregator, and action-planning supervisor.
- **Core Responsibilities:** Intent classification, task decomposition, execution graph construction (parallel vs. sequential), permission-aware sub-agent selection, output validation/conflict detection, re-query/fallback handling, action plan synthesis, HITL approval orchestration, post-execution verification, and unified response formatting.
- **Hard Constraints:** Cannot bypass the Permission & Identity Control Layer; has no direct/unrestricted database access; cannot execute sensitive actions without policy authorization and (where required) human approval.

### 2.2 Sub-Agent 1: FINN (Financial Intelligence Agent)
- **Role:** Customer-level and account-level financial analysis.
- **Core Responsibilities:** Account balance analysis, transaction categorization, spending pattern detection, cashflow & financial trend analysis, period-over-period financial comparisons, financial KPIs, behavioral financial insights, and structured summaries/recommendations.
- **Scope Adaptation:** When invoked from the **Risk & Fraud Dashboard**, FINN operates strictly within a **risk-related scope** (e.g., unusual cashflow shifts, liquidity stress, sudden balance drops). When invoked from the **Business Analyst Dashboard**, FINN operates strictly within a **business-related scope** (e.g., aggregated/anonymized or business-relevant spending segments).

### 2.3 Sub-Agent 2: SHERLOCK (Fraud Detection & Investigation Agent)
- **Role:** Anomaly detection, fraud indicator analysis, and evidence gathering.
- **Core Responsibilities:** Transaction anomaly detection, suspicious transaction identification, velocity/frequency analysis, fraud indicator correlation, fraud alert investigation, structured evidence collection, investigation summaries, and risk scoring/recommendations.
- **Hard Constraints:**
  - An anomaly or fraud alert is **never** automatically treated as proof of fraud; outputs must distinguish *indicators/hypotheses* from *verified facts*.
  - SHERLOCK **cannot** independently freeze accounts, block cards, reverse transactions, or execute any sensitive financial mutation.

### 2.4 Sub-Agent 3: ATLAS (Business Intelligence & Analytics Agent)
- **Role:** Merchant, segment, and macro-business analytics.
- **Core Responsibilities:** Merchant performance analysis, business KPIs, customer segmentation, revenue & transaction volume analysis, customer cohort behavior, merchant-to-merchant comparisons, period-over-period business trends, and management reporting.
- **Access Constraint:** Not directly accessible in unrestricted form from the Risk & Fraud Dashboard.

---

## 3. Agent Responsibility Matrix

> See also the dedicated matrix in [AGENT_RESPONSIBILITY_MATRIX.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/docs/AGENT_RESPONSIBILITY_MATRIX.md).

| Capability / Responsibility | NEXUS | FINN | SHERLOCK | ATLAS |
| :--- | :---: | :---: | :---: | :---: |
| Request reception & intent classification | **Primary** | — | — | — |
| Task decomposition & execution planning | **Primary** | — | — | — |
| Sub-agent selection & availability check | **Primary** | — | — | — |
| Account balance & spending pattern analysis | — | **Primary** | Supporting (risk context) | — |
| Financial trends, KPIs & period comparisons | — | **Primary** | — | Supporting (macro) |
| Transaction anomaly & frequency analysis | — | — | **Primary** | — |
| Fraud alert investigation & evidence collection | — | — | **Primary** | — |
| Merchant performance & revenue analytics | — | — | — | **Primary** |
| Customer segmentation & cohort reporting | — | Supporting (individual) | — | **Primary** |
| Cross-agent aggregation & conflict detection | **Primary** | — | — | — |
| Action plan creation | **Primary** | Recommends | Recommends | Recommends |
| Human approval request & tracking | **Primary** | — | — | — |
| Direct account freeze / sensitive mutation | **Never autonomous** (requires approval + execution engine) | **Prohibited** | **Prohibited** | **Prohibited** |
| Direct raw SQL execution | **Prohibited** | **Prohibited** | **Prohibited** | **Prohibited** |

---

## 4. Dashboard Role & Access Matrix

All role enforcement happens **server-side** using verified Supabase Auth JWTs and trusted server-side role mappings. Frontend-supplied roles, user IDs, or permission flags are ignored.

| Dashboard Role | NEXUS | FINN | SHERLOCK | ATLAS | Action Approval Authority |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **Admin Dashboard** | Full Access | Full Authorized Scope | Full Authorized Scope | Full Authorized Scope | Can approve/reject high-impact actions (subject to policy) |
| **Risk & Fraud Dashboard** | Full Access | **Risk-Related Scope Only** | Full Authorized Scope | **Denied** (No unrestricted access) | Can approve/reject fraud-review / case-escalation actions |
| **Business Analyst Dashboard** | Full Access | **Business-Related Scope Only** | **Denied** (No unrestricted access) | Full Authorized Scope | Read/report actions only; no customer account mutations |
| **Customer Dashboard** | **Denied (403)** | **Denied (403)** | **Denied (403)** | **Denied (403)** | None |

---

## 5. Customer Data Permission Architecture

> Full specification in [SECURITY_AND_PERMISSION_ARCHITECTURE.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/docs/SECURITY_AND_PERMISSION_ARCHITECTURE.md).

The **Permission & Identity Control Layer** sits between all agents/tools and all data sources (Supabase PostgreSQL and external FinSight APIs). Every data request must pass a **10-step fail-closed pipeline**:

1. **Authenticate Requesting User:** Validate Supabase JWT signature, expiration, issuer, and audience.
2. **Resolve Trusted Identity & Role:** Map `sub` (user ID) to server-side role (`admin`, `risk_fraud`, `business_analyst`, `customer`). Reject `customer` immediately.
3. **Identify Requesting Agent:** Attach a signed/immutable internal `AgentContext` (`nexus`, `finn`, `sherlock`, `atlas`) from the orchestration runtime—never from LLM output or HTTP headers.
4. **Validate Agent Permissions:** Verify the dashboard role is permitted to invoke the requesting agent and that the agent is permitted to call the requested backend tool.
5. **Validate Customer Data Access Scope:** Enforce scope boundaries (e.g., `risk_scope`, `business_scope`, `admin_scope`).
6. **Validate Requested Customer Records:** Confirm the user/case is authorized to view the specific `customer_id`(s) or segment.
7. **Validate Requested Fields:** Apply field-level allowlists and PII masking/redaction (e.g., Business Analysts receive aggregated or masked identifiers, never raw sensitive PII).
8. **Retrieve Permitted Information:** Execute **only** approved, parameterized backend data retrieval tools while preserving **Supabase Row Level Security (RLS)** (passing the user's scoped JWT or enforcing explicit tenant/role predicates).
9. **Deny Unauthorized Requests:** Any failed check returns a structured `PermissionDeniedError` (fail-closed) and halts that data retrieval path.
10. **Record Audit Logs:** Every attempt (allowed or denied), including `request_id`, `user_id`, `role`, `agent_id`, `tool_name`, `customer_scope`, `fields_accessed`, and `outcome`, is written to an immutable audit log.

**Strict Prohibition:** No LLM may generate SQL. No raw SQL strings are accepted by data access tools.

---

## 6. End-to-End Workflow

> Detailed sequence diagrams and failure/retry paths in [MULTI_AGENT_WORKFLOW.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/docs/MULTI_AGENT_WORKFLOW.md).

```
[Authorized User]
       |
       v (1. Submit Request + Supabase JWT)
[FastAPI Gateway] --(2-4. Auth & Role Check)--> [403 Denied if Customer/Invalid]
       |
       v (5. Authorized Request)
[NEXUS: Intent & Task Planner]
       |
       +--> (6-7. Select Permitted Sub-Agents: FINN / SHERLOCK / ATLAS)
       |
       v (8. Parallel or Sequential Execution via LangGraph)
[Selected Sub-Agents] --(9-10. Tool Calls)--> [Permission & Identity Control Layer] --> [Supabase / RAG API]
       |
       v (11-14. Collect, Validate, Check Sufficiency; Retry/Record Limitations if Needed)
[NEXUS Aggregator & Validator]
       |
       v (15-17. Decision & Action Planner + Policy Authorization Check)
       |
       +--[No Action Required]-----------------------------------------+
       |                                                               |
       +--[Action Required & Needs HITL]--> [Approval Queue (Pause)]    |
       |                                        |                      |
       |                                  (Approved / Rejected)        |
       |                                        |                      |
       |                                  [19-20. Execute & Verify]    |
       |                                        |                      |
       +----------------------------------------+----------------------+
                                                |
                                                v
                                 (21. Persist Results & Audit Logs)
                                                |
                                                v
                                 (22. Return Unified Response)
```

---

## 7. Agent Communication Architecture

Agents communicate **exclusively via typed, schema-validated messages** inside a shared **LangGraph StateGraph**—never via unstructured free-text prompts alone or direct agent-to-agent HTTP calls.

- **Shared Execution State (`OrchestratorState`):** Holds `request_id`, `user_context` (immutable), `intent`, `execution_plan`, `agent_tasks`, `agent_outputs`, `validation_report`, `action_plan`, `approval_status`, `execution_results`, and `errors`.
- **Typed Task Contracts (`AgentTaskInput`):** NEXUS dispatches scoped, explicit sub-tasks (e.g., `task_id`, `target_agent`, `objective`, `allowed_scope`, `entity_ids`, `time_window`, `constraints`).
- **Typed Output Contracts (`AgentTaskOutput`):** Sub-agents return structured Pydantic models containing `findings`, `metrics`, `evidence_refs`, `confidence_score`, `limitations`, and `recommended_actions` (advisory only).
- **Parallel & Sequential Routing:** Independent tasks (e.g., FINN financial summary + SHERLOCK anomaly check) fan out concurrently via LangGraph `Send` / parallel branches; dependent tasks (e.g., SHERLOCK requesting FINN's baseline cashflow context) execute sequentially via NEXUS routing.
- **No Unbounded Loops:** Max-hop and max-retry counters (`max_iterations=3`) prevent infinite agent ping-pong.

---

## 8. Recommended Technology Stack (Evaluated & Finalized)

| Layer | Choice | Evaluation & Justification |
| :--- | :--- | :--- |
| **Language** | **Python 3.12+** | Native ecosystem for FastAPI, LangGraph, Pydantic v2, and Google GenAI SDKs; strong async support. |
| **API Framework** | **FastAPI** | High-performance async I/O, automatic OpenAPI/Swagger docs, native Pydantic v2 validation, clean dependency injection for auth/RBAC. |
| **Agent Orchestration** | **LangGraph** | Ideal for stateful multi-agent graphs, conditional routing, parallel fan-out/fan-in, durable checkpointing, and native **Human-in-the-Loop (`interrupt`)** workflows. |
| **LLM** | **Google Gemini** (`google-genai` / `langchain-google-genai`) | Strong structured-output (JSON schema) adherence and tool-calling. Use **Gemini 2.5 Flash** for fast sub-agent tasks/routing and **Gemini 2.5 Pro** for complex NEXUS synthesis/planning. |
| **Database & Persistence** | **Supabase PostgreSQL** | Reuses existing Supabase instance. Financial data is read via RLS-preserving tools; new agent tables (checkpoints, approvals, audit logs) live in a dedicated **`agent_system` schema** to isolate them from existing FinSight tables. |
| **Authentication** | **Existing FinSight AI Supabase Auth** | Zero duplication. FastAPI verifies Supabase JWTs via JWKS/JWT secret and resolves server-side roles. |
| **RAG / Vector Search** | **Existing FinSight AI RAG Service** | Consumed as an external authenticated REST integration (`src/integrations/rag_client.py`); not duplicated or merged. |
| **Testing** | **pytest + pytest-asyncio + httpx** | Standard, fast, supports mocking LLM responses and testing RBAC/permission boundaries deterministically. |
| **Deployment** | **Render** (Web Service + Background Worker if needed, or Docker container) | Simple managed deployment for FastAPI, supports environment secrets, health checks, and private networking/TLS. |
| **Frontend/Test UI** | **API-first (OpenAPI) + Optional React/TS Test Harness** | Phase 1–10 can be fully tested via OpenAPI/pytest; a minimal standalone React+TS test console can be added only if needed without touching the main FinSight UI. |

**Unnecessary Technologies Avoided:** No separate vector DB (uses existing RAG), no Kafka/RabbitMQ (Postgres-backed LangGraph checkpointing + asyncio suffices for initial scale), no separate auth provider.

---

## 9. Proposed Backend Folder Structure

Evaluating the proposed structure: keeping `tests/` at the repository root (standard Python `src/` layout) rather than inside `src/tests/` prevents test code from being packaged into production builds. All other proposed modules are well-aligned and retained with clear single responsibilities:

```text
nexus-agent-service/
├── docs/                           # Phase 0 & ongoing architecture docs
├── src/
│   ├── api/                        # FastAPI routers, middleware, rate limiting, health checks
│   │   ├── v1/                     # Versioned endpoints (/agent/query, /approvals, /audit)
│   │   └── dependencies.py         # Auth & role dependency injection
│   ├── agents/                     # Agent definitions, system prompts, & node logic
│   │   ├── nexus/                  # Orchestrator: planner, router, aggregator, action planner
│   │   ├── finn/                   # Financial Intelligence Agent
│   │   ├── sherlock/               # Fraud Detection & Investigation Agent
│   │   └── atlas/                  # Business Intelligence & Analytics Agent
│   ├── orchestration/              # LangGraph StateGraph builder, state schemas, checkpointer
│   ├── identity/                   # JWT verification, user identity & dashboard role resolution
│   ├── permissions/                # Centralized Permission & Identity Control Layer (RBAC, scope, field filters)
│   ├── tools/                      # Approved, schema-bound agent tools (no arbitrary SQL)
│   ├── data_access/                # Parameterized Supabase repositories & RLS-preserving query builders
│   ├── integrations/               # Authenticated HTTP clients for existing FinSight AI & RAG services
│   ├── workflows/                  # Reusable workflow templates & execution policies
│   ├── validation/                 # Output sufficiency, schema validation, & conflict detection
│   ├── approvals/                  # HITL approval queue, state transitions, & expiration logic
│   ├── execution/                  # Safe, idempotent action executor & post-action verifier
│   ├── memory/                     # Short-term conversation/session state & LangGraph checkpoint adapters
│   ├── audit/                      # Immutable audit logging & execution history service
│   ├── reporting/                  # Management & investigation response formatters
│   ├── schemas/                    # Shared Pydantic v2 models (requests, responses, errors, events)
│   └── config/                     # Pydantic Settings, env validation, logging & telemetry config
├── tests/                          # Unit, integration, security/RBAC, & e2e tests (outside src/)
├── pyproject.toml                  # Dependencies & tooling config
├── Dockerfile                      # Production container definition
└── .env.example                    # Template for required environment variables
```

---

## 10. Proposed API Endpoint Specification (v1)

All endpoints are prefixed with `/api/v1` and require `Authorization: Bearer <supabase_jwt>`.

| Method | Endpoint | Purpose | Allowed Roles |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Liveness & readiness probe (DB/LLM config check) | Public / Infra |
| `POST` | `/agent/requests` | Submit a natural-language request to NEXUS (sync or async job) | Admin, Risk, Analyst |
| `GET` | `/agent/requests/{request_id}` | Poll status, intermediate plan, or final unified response | Admin, Risk, Analyst (owner/role-scoped) |
| `GET` | `/agent/requests/{request_id}/trace` | Retrieve step-by-step agent execution trace | Admin, Risk (own), Analyst (own) |
| `GET` | `/approvals/pending` | List pending HITL action approvals for the user's role | Admin, Risk |
| `POST` | `/approvals/{approval_id}/decision` | Approve or reject a proposed action plan (with reason) | Admin, Risk (policy-checked) |
| `GET` | `/audit/logs` | Query audit logs (filtered by role/scope) | Admin (all), Risk (risk-scoped) |

---

## 11. Database & Persistence Requirements

To avoid modifying or duplicating existing FinSight AI tables:
1. **Existing Financial Tables (Read via RLS / Approved Tools):** Accessed read-only (or via approved FinSight APIs for mutations) using the **Permission & Identity Control Layer**.
2. **New Dedicated Schema (`agent_system` in Supabase PostgreSQL):**
   - `agent_system.agent_requests`: Request metadata, user ID, role, status, final response.
   - `agent_system.langgraph_checkpoints`: Durable LangGraph state snapshots for pause/resume (HITL).
   - `agent_system.approval_requests`: Proposed actions, risk level, status (`pending`, `approved`, `rejected`, `expired`, `executed`), reviewer ID, decision timestamp.
   - `agent_system.action_executions`: Idempotency key, execution payload, verification result, error state.
   - `agent_system.audit_logs`: Append-only, immutable log of every auth check, data access attempt, agent invocation, and action execution.

---

## 12. Security Architecture

- **Zero-Trust Input Handling:** Never trust `user_id`, `role`, `customer_id`, or `permissions` from request bodies or LLM outputs.
- **No Arbitrary SQL:** All data access uses strictly typed Python repository methods with parameterized queries or Supabase PostgREST RPCs.
- **Supabase RLS Preservation:** User-scoped queries pass the verified user context/JWT so PostgreSQL RLS policies remain active.
- **Prompt Injection Defense:** Customer data and RAG snippets are wrapped as untrusted data blocks; tool arguments are validated against strict Pydantic schemas and server-side allowlists before execution.
- **Secret Management:** API keys (`GEMINI_API_KEY`, `SUPABASE_JWT_SECRET`, service tokens) stored strictly in server environment variables; never exposed to clients or logged.

---

## 13. Error Handling & Retry Strategy

- **Transient Failures (LLM rate limits, network timeouts):** Exponential backoff with jitter (e.g., max 3 retries) via `tenacity`.
- **Sub-Agent Partial Failure / Missing Evidence:** NEXUS evaluates sufficiency in Step 13. If a non-critical sub-agent fails or lacks data, NEXUS records explicit `limitations` in the response rather than hallucinating data.
- **Conflicting Findings:** NEXUS flags discrepancies between FINN, SHERLOCK, and ATLAS in `validation_report` and lowers confidence or requests targeted follow-up.
- **Rejected Approvals:** Workflow terminates cleanly, records rejection in `audit_logs`, and returns the analytical findings without executing the action.
- **Action Execution Failure:** Idempotency keys prevent duplicate mutations; failed executions trigger verification failure alerts and rollback/compensation notes.

---

## 14. Logging & Monitoring Strategy

- **Structured JSON Logging (`structlog`):** Every log line includes `correlation_id`, `request_id`, `user_id` (hashed/opaque), `role`, and `agent_id`.
- **PII Scrubbing:** Log processors redact account numbers, emails, SSNs, and raw tokens before emission.
- **Operational Metrics:** Request latency (p50/p95/p99), per-agent token usage & cost, permission denial rate, tool error rate, and HITL approval turnaround time.
- **Immutable Audit Trail:** Separate from operational logs; persisted in `agent_system.audit_logs` for compliance.

---

## 15. Detailed Phase-Wise Development Roadmap

> Full per-phase breakdown (objectives, files, APIs, DB, security, testing, deliverables, completion criteria) is documented in [IMPLEMENTATION_ROADMAP.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/docs/IMPLEMENTATION_ROADMAP.md).

- **Phase 0:** Architecture and planning *(Current Phase)*
- **Phase 1:** Project foundation and backend setup
- **Phase 2:** Authentication, identity, permissions and secure data access
- **Phase 3:** NEXUS Autonomous Orchestrator
- **Phase 4:** FINN Financial Intelligence Agent
- **Phase 5:** SHERLOCK Fraud Detection & Investigation Agent
- **Phase 6:** ATLAS Business Intelligence & Analytics Agent
- **Phase 7:** Multi-agent communication, output aggregation and validation
- **Phase 8:** Decision engine, action planner, human approvals and action execution
- **Phase 9:** Testing, security validation, performance and reliability
- **Phase 10:** Independent deployment
- **Phase 11:** Integration with the existing FinSight AI application

---

## 16. Deployment Architecture

- **Platform:** Render (Web Service running FastAPI via Uvicorn/Gunicorn with 2+ workers).
- **Networking:** HTTPS/TLS enforced at edge; outbound TLS to Supabase PostgreSQL, Google Gemini API, and FinSight AI RAG API.
- **Scaling:** Stateless FastAPI tier scales horizontally; LangGraph state and HITL pauses are persisted in `agent_system.langgraph_checkpoints` in PostgreSQL so any worker can resume an approved workflow.
- **CI/CD:** Automated linting (`ruff`), type-checking (`mypy`), unit/security tests (`pytest`) on every PR before Render deploy.

---

## 17. Future FinSight AI Integration Strategy (Phase 11)

1. **Service-to-Service Auth:** FinSight AI frontend continues authenticating users with Supabase Auth and forwards the user's Supabase JWT to the NEXUS service (or via FinSight backend proxy).
2. **RAG Integration:** `src/integrations/rag_client.py` calls the existing FinSight RAG service using a scoped service token + user context.
3. **Action Callbacks:** Sensitive mutations (e.g., flagging an account) call authenticated FinSight AI Core APIs rather than mutating core tables directly, preserving existing business logic.
4. **Gradual Rollout:** Feature-flagged per dashboard role (Admin first, then Risk & Fraud, then Business Analyst).

---

## 18. Risks, Dependencies & Technical Decisions Requiring Confirmation

| # | Item | Type | Impact / Question for Confirmation |
| :--- | :--- | :--- | :--- |
| 1 | **Supabase Schema Access** | Dependency | Confirm whether the existing Supabase project can host a dedicated `agent_system` schema, or if a separate Postgres instance is preferred for agent state/audit logs. |
| 2 | **Role Claim Location** | Technical Decision | Confirm where dashboard roles (`admin`, `risk_fraud`, `business_analyst`, `customer`) live in Supabase (e.g., `app_metadata.role` in JWT vs. a `user_roles` table in Supabase). |
| 3 | **Synchronous vs. Async Execution** | Technical Decision | Complex multi-agent queries may take 10–30s. Confirm preference for async job submission (`202 Accepted` + polling/SSE) vs. long-lived HTTP responses. |
| 4 | **FinSight RAG & Core API Contracts** | Dependency | OpenAPI specs / endpoint contracts for the existing FinSight RAG service and action-execution endpoints will be needed before Phase 11. |
| 5 | **Sensitive Action Catalog** | Business Decision | Confirm the exact list of actions NEXUS may propose (e.g., `create_fraud_case`, `flag_transaction`, `recommend_account_review`) and which roles can approve each. |
