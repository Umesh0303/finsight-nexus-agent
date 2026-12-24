# FinSight AI — Detailed Phase-Wise Implementation Roadmap

This roadmap defines **Phases 0 through 11** for building, testing, deploying, and integrating the independent FinSight AI Multi-Agent System. Each phase is gated by explicit completion criteria.

---

## Phase 0: Architecture and Planning *(Current Phase)*

- **Objectives:** Finalize system architecture, agent boundaries, security/permission model, tech stack, folder structure, and roadmap before writing any code.
- **Features:** Complete architectural blueprint, threat model, workflow spec, and API/DB design.
- **Components & Modules:** `docs/` only.
- **Dependencies:** User confirmation on open technical decisions (Section 18 of master plan).
- **Files to Create:** `docs/PHASE_0_ARCHITECTURE_AND_IMPLEMENTATION_PLAN.md`, `docs/AGENT_RESPONSIBILITY_MATRIX.md`, `docs/SECURITY_AND_PERMISSION_ARCHITECTURE.md`, `docs/MULTI_AGENT_WORKFLOW.md`, `docs/IMPLEMENTATION_ROADMAP.md`.
- **APIs to Implement:** None (specification only).
- **Database Requirements:** Schema design only (`agent_system`).
- **Security Requirements:** Define 10-step Permission & Identity Control Layer, RLS preservation, no-SQL policy.
- **Testing Requirements:** Architecture review and sign-off.
- **Expected Deliverables:** 5 Phase 0 Markdown documents.
- **Completion Criteria:** User approves Phase 0 deliverables and confirms open decisions.

---

## Phase 1: Project Foundation and Backend Setup

- **Objectives:** Initialize the independent Python/FastAPI service repository, configuration management, logging, and CI tooling.
- **Features:** Health endpoint, structured JSON logging, Pydantic settings, error-handling middleware, Docker setup.
- **Components & Modules:** `src/config/`, `src/api/`, `src/schemas/`, `tests/`.
- **Dependencies:** Phase 0 approval.
- **Files to Create:** `pyproject.toml`, `.env.example`, `Dockerfile`, `src/main.py`, `src/config/settings.py`, `src/config/logging.py`, `src/api/v1/health.py`, `src/schemas/common.py`, `tests/test_health.py`.
- **APIs to Implement:** `GET /api/v1/health`.
- **Database Requirements:** Connection pool/client configuration test (no migrations yet).
- **Security Requirements:** Env-based secret loading (`pydantic-settings`), PII log scrubbing, CORS lockdown.
- **Testing Requirements:** `pytest` suite verifying `/api/v1/health` and settings validation; `ruff` and `mypy` passing.
- **Expected Deliverables:** Runnable FastAPI skeleton with passing health checks.
- **Completion Criteria:** Service boots locally, `/api/v1/health` returns `200 OK`, CI checks pass.

---

## Phase 2: Authentication, Identity, Permissions and Secure Data Access

- **Objectives:** Implement Supabase Auth JWT verification, trusted role resolution, the 10-step Permission & Identity Control Layer, RLS-preserving repositories, and immutable audit logging.
- **Features:** JWT middleware, role-based access gate (blocking `customer`), scope & field-level filtering, parameterized data tools, audit log persistence.
- **Components & Modules:** `src/identity/`, `src/permissions/`, `src/data_access/`, `src/audit/`, `src/tools/base.py`.
- **Dependencies:** Phase 1; Supabase project URL/JWKS and `agent_system` schema access.
- **Files to Create:** `src/identity/jwt_verifier.py`, `src/identity/role_resolver.py`, `src/permissions/controller.py`, `src/permissions/policies.py`, `src/permissions/field_filter.py`, `src/data_access/supabase_client.py`, `src/data_access/repositories.py`, `src/audit/logger.py`, `src/api/dependencies.py`, `tests/security/test_permissions.py`.
- **APIs to Implement:** Auth-protected `GET /api/v1/audit/logs` (initial stub/query).
- **Database Requirements:** Create `agent_system.audit_logs` table (append-only) and verify RLS-preserving read queries against existing tables.
- **Security Requirements:** Fail-closed default deny; reject `customer` role with `403`; ignore client-supplied roles/IDs; zero raw SQL.
- **Testing Requirements:** Comprehensive negative/adversarial tests: expired JWT, tampered JWT, `customer` role rejection, cross-role agent denial, field redaction checks, audit log emission on both `ALLOW` and `DENY`.
- **Expected Deliverables:** Hardened Permission & Identity Control Layer.
- **Completion Criteria:** 100% of permission matrix & RLS/field-filter tests pass.

---

## Phase 3: NEXUS Autonomous Orchestrator

- **Objectives:** Build the core LangGraph `StateGraph`, NEXUS intent classifier, task planner, permission-aware router, and request/trace APIs.
- **Features:** Intent detection, task decomposition, DAG planning, role-aware sub-agent selection, Postgres checkpointing, execution tracing.
- **Components & Modules:** `src/agents/nexus/`, `src/orchestration/`, `src/memory/`, `src/workflows/`, `src/api/v1/agent_requests.py`.
- **Dependencies:** Phase 2; Google Gemini API key.
- **Files to Create:** `src/orchestration/state.py`, `src/orchestration/graph.py`, `src/memory/checkpointer.py`, `src/agents/nexus/planner.py`, `src/agents/nexus/router.py`, `src/api/v1/agent_requests.py`, `tests/unit/test_nexus_router.py`.
- **APIs to Implement:** `POST /api/v1/agent/requests`, `GET /api/v1/agent/requests/{request_id}`, `GET /api/v1/agent/requests/{request_id}/trace`.
- **Database Requirements:** `agent_system.agent_requests`, `agent_system.langgraph_checkpoints`.
- **Security Requirements:** NEXUS receives immutable `UserContext`; router enforces role-to-agent allowlist before dispatching.
- **Testing Requirements:** Deterministic unit tests (mocked Gemini) verifying intent decomposition and role-restricted routing (e.g., Analyst never routes to SHERLOCK).
- **Expected Deliverables:** Working NEXUS orchestrator skeleton with mockable sub-agent nodes.
- **Completion Criteria:** Requests flow through NEXUS, persist state, and enforce role routing.

---

## Phase 4: FINN Financial Intelligence Agent

- **Objectives:** Implement FINN for customer financial analysis, balance/transaction insights, spending patterns, and KPIs.
- **Features:** Account balance analysis, transaction categorization, period-over-period comparisons, `risk_scope` vs. `business_scope` vs. `admin_scope` adaptation.
- **Components & Modules:** `src/agents/finn/`, `src/tools/financial_tools.py`.
- **Dependencies:** Phase 2 & 3.
- **Files to Create:** `src/agents/finn/agent.py`, `src/agents/finn/prompts.py`, `src/agents/finn/schemas.py`, `src/tools/financial_tools.py`, `tests/agents/test_finn.py`.
- **APIs to Implement:** Invoked via NEXUS (`POST /api/v1/agent/requests`).
- **Database Requirements:** Read-only parameterized queries on accounts & transactions via `src/data_access/`.
- **Security Requirements:** FINN tools enforce `risk_scope` and `business_scope` field redaction via Permission Layer.
- **Testing Requirements:** Unit & integration tests for KPI calculations, scope redaction, and empty-data handling.
- **Expected Deliverables:** Operational FINN sub-agent returning structured `FinancialAnalysisOutput`.
- **Completion Criteria:** FINN accurately computes financial summaries within scope constraints.

---

## Phase 5: SHERLOCK Fraud Detection & Investigation Agent

- **Objectives:** Implement SHERLOCK for anomaly detection, velocity/frequency analysis, alert investigation, and evidence collection.
- **Features:** Anomaly & outlier detection, suspicious pattern correlation, structured evidence packets, non-conclusive risk scoring.
- **Components & Modules:** `src/agents/sherlock/`, `src/tools/fraud_tools.py`.
- **Dependencies:** Phase 2 & 3.
- **Files to Create:** `src/agents/sherlock/agent.py`, `src/agents/sherlock/prompts.py`, `src/agents/sherlock/schemas.py`, `src/tools/fraud_tools.py`, `tests/agents/test_sherlock.py`.
- **APIs to Implement:** Invoked via NEXUS.
- **Database Requirements:** Read-only parameterized queries on fraud alerts, transaction velocity, and device/merchant signals.
- **Security Requirements:** Denied for Business Analyst role; **cannot** execute account freezes or mutations; output schema separates `indicators` from `verified_facts`.
- **Testing Requirements:** Tests verifying Business Analyst denial, non-mutation guarantee, and evidence-backed risk summaries.
- **Expected Deliverables:** Operational SHERLOCK sub-agent returning `FraudInvestigationOutput`.
- **Completion Criteria:** SHERLOCK investigates alerts safely without overclaiming proof or mutating state.

---

## Phase 6: ATLAS Business Intelligence & Analytics Agent

- **Objectives:** Implement ATLAS for merchant performance, customer segmentation, revenue/volume analytics, and management reporting.
- **Features:** Merchant comparisons, cohort/segment breakdowns, period-over-period business trends, executive summaries.
- **Components & Modules:** `src/agents/atlas/`, `src/tools/analytics_tools.py`, `src/reporting/`.
- **Dependencies:** Phase 2 & 3.
- **Files to Create:** `src/agents/atlas/agent.py`, `src/agents/atlas/prompts.py`, `src/agents/atlas/schemas.py`, `src/tools/analytics_tools.py`, `src/reporting/formatter.py`, `tests/agents/test_atlas.py`.
- **APIs to Implement:** Invoked via NEXUS.
- **Database Requirements:** Parameterized aggregate queries on merchants, cohorts, and revenue metrics.
- **Security Requirements:** Denied unrestricted access from Risk & Fraud role; PII stripped from segment outputs.
- **Testing Requirements:** Tests verifying Risk & Fraud denial, aggregate accuracy, and PII absence in business reports.
- **Expected Deliverables:** Operational ATLAS sub-agent returning `BusinessAnalyticsOutput`.
- **Completion Criteria:** ATLAS delivers accurate merchant/business reports within role boundaries.

---

## Phase 7: Multi-Agent Communication, Output Aggregation and Validation

- **Objectives:** Enable parallel/sequential sub-agent collaboration, cross-agent output aggregation, sufficiency checks, and conflict detection.
- **Features:** Parallel LangGraph fan-out/fan-in, sequential dependency chaining, schema & evidence validation, bounded retries, explicit limitation reporting.
- **Components & Modules:** `src/agents/nexus/aggregator.py`, `src/validation/validator.py`, `src/validation/conflict_detector.py`.
- **Dependencies:** Phases 3, 4, 5, 6.
- **Files to Create:** `src/agents/nexus/aggregator.py`, `src/validation/validator.py`, `src/validation/conflict_detector.py`, `tests/integration/test_multi_agent_flow.py`.
- **APIs to Implement:** Enhanced `GET /api/v1/agent/requests/{request_id}` with `validation_report` and `limitations`.
- **Database Requirements:** Store intermediate agent outputs and validation reports in `agent_requests` / checkpoints.
- **Security Requirements:** Cross-agent context passing strips unauthorized fields before sharing between sub-agents.
- **Testing Requirements:** Integration tests for parallel execution, partial agent failure, conflicting FINN/SHERLOCK outputs, and bounded retry limits.
- **Expected Deliverables:** Validated multi-agent synthesis pipeline.
- **Completion Criteria:** NEXUS reliably aggregates multi-agent outputs, surfaces conflicts, and never fabricates missing evidence.

---

## Phase 8: Decision Engine, Action Planner, Human Approvals and Action Execution

- **Objectives:** Implement NEXUS action planning, policy authorization, LangGraph HITL pause/resume, idempotent execution, and post-execution verification.
- **Features:** `ActionPlan` synthesis, approval queue, approve/reject endpoints, idempotent action executor, post-action verifier.
- **Components & Modules:** `src/agents/nexus/action_planner.py`, `src/approvals/`, `src/execution/`, `src/api/v1/approvals.py`.
- **Dependencies:** Phase 7.
- **Files to Create:** `src/agents/nexus/action_planner.py`, `src/approvals/policy.py`, `src/approvals/service.py`, `src/execution/executor.py`, `src/execution/verifier.py`, `src/api/v1/approvals.py`, `tests/integration/test_hitl_execution.py`.
- **APIs to Implement:** `GET /api/v1/approvals/pending`, `POST /api/v1/approvals/{approval_id}/decision`.
- **Database Requirements:** `agent_system.approval_requests`, `agent_system.action_executions`.
- **Security Requirements:** Mandatory HITL for sensitive actions; fresh JWT required for approval; idempotency keys prevent duplicate execution; full audit trail.
- **Testing Requirements:** Tests for approval pause/resume, rejection handling, unauthorized approver rejection (`403`), duplicate execution prevention, and verification failure handling.
- **Expected Deliverables:** End-to-end HITL action planning and verified execution system.
- **Completion Criteria:** Approved actions execute once and verify; rejected actions halt cleanly.

---

## Phase 9: Testing, Security Validation, Performance and Reliability

- **Objectives:** Harden the system with end-to-end tests, security/penetration tests, prompt-injection tests, load/latency benchmarks, and observability.
- **Features:** Full E2E test suite, prompt-injection test suite, rate limiting, circuit breakers/timeouts, metrics/alerting hooks.
- **Components & Modules:** `tests/e2e/`, `tests/security/`, `src/api/middleware/`.
- **Dependencies:** Phase 8.
- **Files to Create:** `tests/e2e/test_workflows.py`, `tests/security/test_prompt_injection.py`, `tests/security/test_rbac_matrix.py`, `src/api/middleware/rate_limit.py`.
- **APIs to Implement:** Rate-limiting & timeout middleware across `/api/v1/*`.
- **Database Requirements:** Audit log retention/indexing check; connection pool stress test.
- **Security Requirements:** Verify zero SQL injection, zero prompt-injection privilege escalation, zero PII leakage in logs/responses.
- **Testing Requirements:** >85% unit/integration coverage; 100% pass on security & RBAC matrix tests; latency & retry verification under simulated LLM/DB faults.
- **Expected Deliverables:** Hardened, benchmarked, security-validated service.
- **Completion Criteria:** All security, reliability, and performance gates pass.

---

## Phase 10: Independent Deployment

- **Objectives:** Deploy the standalone multi-agent service to production/staging (Render) with CI/CD, secrets, and monitoring.
- **Features:** Production Dockerfile, Render blueprint (`render.yaml`), automated CI/CD, live health & smoke tests.
- **Components & Modules:** Root deployment configs.
- **Dependencies:** Phase 9; Render account & production/staging Supabase/Gemini credentials.
- **Files to Create:** `render.yaml`, `.github/workflows/ci.yml` (or equivalent CI config).
- **APIs to Implement:** Live HTTPS `/api/v1/*` endpoints.
- **Database Requirements:** Apply `agent_system` schema to target Supabase environment.
- **Security Requirements:** TLS everywhere, production secrets in Render env groups, strict CORS allowlist.
- **Testing Requirements:** Post-deploy smoke tests (`/health`, auth rejection, sample read-only query).
- **Expected Deliverables:** Independently running, publicly/privately reachable NEXUS service URL.
- **Completion Criteria:** Service runs stably in Render with passing smoke tests and monitoring.

---

## Phase 11: Integration with Existing FinSight AI Application

- **Objectives:** Connect the deployed NEXUS service to the existing FinSight AI platform, RAG service, and dashboards via authenticated APIs.
- **Features:** FinSight RAG API client, FinSight Core action-callback client, dashboard UI integration, phased role rollout.
- **Components & Modules:** `src/integrations/rag_client.py`, `src/integrations/finsight_core_client.py` (plus coordinated changes in the separate FinSight AI repo).
- **Dependencies:** Phase 10; existing FinSight AI RAG & Core API contracts.
- **Files to Create:** `src/integrations/rag_client.py`, `src/integrations/finsight_core_client.py`, `tests/integration/test_finsight_integration.py`.
- **APIs to Implement:** Client integrations consuming FinSight RAG & Core APIs.
- **Database Requirements:** None (uses existing FinSight APIs & `agent_system` schema).
- **Security Requirements:** Mutual/scoped service tokens + forwarded user Supabase JWT; preserve existing FinSight RLS and business rules.
- **Testing Requirements:** Staging E2E tests from Admin, Risk & Fraud, Business Analyst, and Customer (must remain `403`) dashboards.
- **Expected Deliverables:** Live integrated FinSight AI Multi-Agent System.
- **Completion Criteria:** All authorized dashboards operate end-to-end in production; Customer Dashboard remains blocked.
