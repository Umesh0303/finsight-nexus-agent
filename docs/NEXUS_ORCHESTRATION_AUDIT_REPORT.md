# NEXUS Agent Orchestration — Audit Report

**Date:** 2026-12-16
**Repository:** NEXUS agent (FinSight AI Multi-Agent Service)
**Branch:** `main` (working tree; no commits made)
**Scope:** Diagnosis, fix, test, and verification of NEXUS sub-agent orchestration.

---

## SHERLOCK Routing Discrepancy — 2026-12-16 Verification Addendum

The exact reported query was traced through API submission, identity resolution, deterministic
classification, LangGraph planning, permission filtering, execution, aggregation, and task
persistence. The complete trace confirms a genuine NEXUS classifier defect:
generic financial context was allowed to add FINN alongside a fraud-investigation request.

**Confirmed before fix**
- Intent: `multi_domain`
- Candidate and selected agents: `FINN + SHERLOCK`
- Root signal: `_STRONG_FINANCIAL_KEYWORDS` included `financial`, and `_WEAK_FINANCIAL_KEYWORDS`
  included `transaction(s)`. The classifier treated those generic context words as explicit
  FINN intent whenever fraud keywords were also present.

**Code correction**
- `src/agents/nexus/classifier.py` removed `financial` from the strong-analysis set.
- `trends` was removed from strong-analysis evidence so business customer trends route to
  ATLAS, while explicit financial trend phrases remain supported through an analysis action
  plus financial context.
- Added explicit-action/context handling for queries such as `"Analyze financial data"`.
- Fraud intent now wins over generic weak transaction or financial context.
- Genuine multiple-domain requests still add FINN, SHERLOCK, or ATLAS based on explicit signals.

**Verified after fix for the five required scenarios**
1. Monthly spending -> `FINN`
2. Suspicious transaction patterns in authorized financial data -> `SHERLOCK`
3. Business revenue and customer trends -> `ATLAS`
4. Monthly spending plus suspicious transactions -> `FINN + SHERLOCK`
5. Artificial intelligence/unrelated text -> no sub-agent

**Verification**
- Focused routing suite: `51 passed`
- Full offline suite: `480 passed, 3 skipped`
- Mypy: `Success: no issues found in 100 source files`
- Ruff: rerun after trace-helper import cleanup
- `git diff --check`: clean

Synthetic fixtures demonstrate routing and code behavior but do not establish live
integration or production readiness.

## 1. Executive Summary

The NEXUS orchestration pipeline was traced end-to-end and found to be **functionally correct** for the reported symptom. The reported Swagger task result
(`HTTP 202`, `completed`, `Intent: unrelated`, `Selected agents: []`, `Limitation: No permitted sub-agents were selected`) is **correct behavior for an
unrelated query**, not a defect. The background worker and task persistence work as designed.

One **verified defect** was found and fixed: `IntentClassifier` over-selected FINN for fraud-investigation queries whose only financial signal is the generic
word `transaction(s)` (e.g. `"Investigate suspicious transactions"` routed to `MULTI_DOMAIN [FINN, SHERLOCK]` instead of `SHERLOCK` only).

## 2. Execution-Path Trace (Investigation)

Every stage of the execution path was inspected and verified working:

| Stage | Finding |
|-------|---------|
| API task submission (`POST /api/v1/agent/tasks`) | Returns `202`, creates in-memory task, starts background LangGraph worker. OK. |
| Request validation | Pydantic v2 `AgentTaskCreateRequest`, `extra="forbid"`, bounded metadata. OK. |
| Identity resolution | Server-side Supabase JWT verification → `IdentityContext`; fail-closed for `customer`/`unassigned`. OK. |
| Intent classification | NEXUS `IntentClassifier` (keyword-based, deterministic). **Defect found** (see §3). |
| NEXUS orchestration | LangGraph `StateGraph`: initialize → classify → plan_and_authorize → execute → aggregate → END. OK. |
| Agent registration | FINN, SHERLOCK, ATLAS adapters registered in `NexusOrchestrator`. OK. |
| Agent capability mapping | Role × Agent matrix + tool/field policies in `permissions/policies.py`. OK. |
| Permission filtering | `AgentRouter.authorize_plan` via `PermissionEngine.authorize_agent` (fail-closed). OK. |
| Sub-agent execution | `ExecutionManager` (concurrency/timeout/retry/dedup); no denied agent executes. OK. |
| Result aggregation | `ResultAggregator` (validation, normalization, conflict detection). OK. |
| Task persistence | `InMemoryTaskRepository` (memory backend; PostgreSQL gated behind owner approval). OK. |

**Root cause of the reported symptom:** the submitted Swagger query was classified as `UNRELATED`, so NEXUS correctly selected zero sub-agents and completed with the
limitation `"No permitted sub-agents were selected for this request."` No code defect caused that specific result.

## 3. Verified Defect & Fix

### Defect
`IntentClassifier.classify("Investigate suspicious transactions")` returned `MULTI_DOMAIN [FINN, SHERLOCK]`. Because `transactions` was treated as a strong
financial-analysis keyword, any query containing it plus fraud keywords was forced into multi-domain, over-selecting FINN. Per the routing requirements this query
must route to **SHERLOCK only**.

### Root cause
The classifier did not distinguish strong financial-analysis intent (`spending`, `balance`, `trend`, …) from the generic word `transaction(s)`, which is equally
the object of a fraud investigation. Whenever financial + fraud keywords co-occurred it returned `MULTI_DOMAIN`.

### Fix — `src/agents/nexus/classifier.py`
- Split financial keywords into `_STRONG_FINANCIAL_KEYWORDS` (explicit financial-analysis intent) and `_WEAK_FINANCIAL_KEYWORDS = {"transaction", "transactions"}`.
- Weak-only financial + fraud → `FRAUD_INVESTIGATION [SHERLOCK]` (fraud intent dominates).
- Weak-only financial alone (no fraud/business) → `FINANCIAL_INTELLIGENCE [FINN]` (preserves `"review my transaction history"` → FINN).
- Strong financial + fraud → `MULTI_DOMAIN [FINN, SHERLOCK]` (unchanged for genuinely multi-domain queries).

### Improvement — `src/validation/aggregator.py`
- When no agents are selected and `plan.intent == UNRELATED`, the limitation now reads:
  `"Query was classified as unrelated to financial intelligence, fraud investigation, or business analytics; no sub-agent applies."`
  This satisfies the requirement to **clearly explain why no agent was selected**. Non-UNRELATED empty-selection cases keep the prior message.

Note: a `contains_mock_data` edit already present in the working tree before this task was preserved (uncommitted work left untouched).

## 4. Changes Made

| File | Change |
|------|--------|
| `src/agents/nexus/classifier.py` | Strong/weak financial keyword split; fraud-dominates-weak-financial routing. |
| `src/validation/aggregator.py` | `IntentCategory` import; UNRELATED-specific "why no agent" limitation message. |
| `tests/nexus/test_routing_and_roles.py` | Added 25 tests: 5 classifier scenarios, 5 admin orchestration, 5 risk-analyst, 5 business-analyst, 5 customer rejection (all roles × 5 scenarios). |

No architecture changes, no new agents, no SQL, no schema/RLS changes, no commits, no pushes.

## 5. Test Results

### Focused routing tests (`tests/nexus/test_routing_and_roles.py`)
**51 passed** — all new and pre-existing routing/role tests pass.

| Request | Expected | Actual |
|---------|----------|--------|
| Analyze monthly spending | FINN | FINN ✓ |
| Investigate suspicious transactions | SHERLOCK | SHERLOCK ✓ |
| Analyze business revenue | ATLAS | ATLAS ✓ |
| Analyze financial trends and investigate suspicious transactions | FINN + SHERLOCK | FINN + SHERLOCK ✓ |
| Unrelated question | No sub-agent | No sub-agent ✓ |

### Role enforcement (unauthorized execution impossible)
All 4 roles verified across all 5 scenarios:
- **Admin:** all permitted agents execute; unrelated → zero agents.
- **Risk Analyst:** FINN + SHERLOCK execute; ATLAS denied (ATLAS-only → `rejected`, never executed).
- **Business Analyst:** FINN + ATLAS execute; SHERLOCK denied (SHERLOCK-only → `rejected`, never executed).
- **Customer:** `403` on task submission; `AuthorizationError` at the NEXUS gate; no agent access for any query.

### Full offline test suite
**480 passed, 3 skipped** (the 3 skips are pre-existing PostgreSQL-dependent tests gated behind owner approval).

### Quality gates
- **Ruff:** `All checks passed!` (src + tests)
- **Mypy:** `Success: no issues found in 100 source files`
- **`git diff --check`:** clean (only pre-existing LF/CRLF warnings)

## 6. Server & Swagger-Equivalent Verification

The local FastAPI server was started (`PERSISTENCE_BACKEND=memory`) and confirmed operational:
- `GET /api/v1/health` → `200 {"status":"ok", ...}`
- `GET /api/v1/ready` → `200 {"status":"ready", ...}`
- `GET /docs` (Swagger UI) → `200`

Because real Swagger authentication requires Supabase credentials (not available in this environment and intentionally not provisioned), the exact Swagger HTTP flow
was reproduced through the ASGI test client with a mocked Supabase identity store — the same FastAPI routers, dependencies, and middleware that `/docs` hits.

**E2E results (admin via POST /api/v1/agent/tasks → poll GET status → GET result):**
- `Analyze monthly spending` → `completed`, selected `[finn]`, successful `[finn]`
- `Investigate suspicious transactions` → `completed`, selected `[sherlock]`, successful `[sherlock]`
- `Analyze business revenue` → `completed`, selected `[atlas]`, successful `[atlas]` (data returned; ATLAS needs no customer scope)
- `Analyze financial trends and investigate suspicious transactions` → `completed`, selected `[finn, sherlock]`, successful `[finn, sherlock]`
- `Unrelated question about the weather` → `completed`, selected `[]`, successful `[]`

**Role enforcement via HTTP:**
- Risk analyst ATLAS-only → `rejected` (ATLAS not executed) ✓
- Business analyst SHERLOCK-only → `rejected` (SHERLOCK not executed) ✓
- Customer submission → `403 Forbidden` ✓

Selected agents were confirmed to have really executed via `successful_agents` in the aggregated result. (FINN/SHERLOCK return no customer-scoped findings/metrics
without a trusted `customer_id` — expected scoped-data behavior, not an orchestration defect.)



## 7. Determinism & Safety Properties Verified

- **Financial calculations deterministic:** FINN uses `decimal.Decimal` throughout; no LLM-generated metrics.
- **Gemini does not fabricate metrics:** Gemini/LLM is only an optional disambiguation hook in sub-agent *intent* classification (system prompt: "Do not invent numbers
  or customer data"), never used for NEXUS routing or financial metrics.
- **No fake/hardcoded agent responses:** agents run deterministic analysis over synthetic fixtures; `SubAgentResponse.is_mock` is truthfully reported.
- **No arbitrary SQL:** all data access goes through the Permission Engine + Approved Tool Gateway with field projection/masking.
- **Never execute denied agents:** `ExecutionManager._execute_single` only runs adapters present in `authorized_contexts` (defense-in-depth context match).
- **Fail-closed defaults:** `customer`/`unassigned` roles denied at NEXUS gate; missing agent scope → `AuthorizationError`.

## 8. Remaining Limitations

- **No live data providers:** FINN/SHERLOCK/ATLAS use deterministic synthetic fixtures by default (`data_source="synthetic_fixture"`, `is_mock=True`). Live
  Supabase/Gemini/FinSight RAG integration is not production-ready (per README).
- **Customer-scoped data requires trusted server scope:** FINN and SHERLOCK need an authorized `customer_id`/`scoped_customer_ids` to return account/transaction
  records. Without it they execute successfully but return no customer data (findings/metrics empty). ATLAS (aggregate business analytics) does not require a
  customer scope.
- **Authentication for real Swagger use** requires a valid Supabase user JWT and configured `SUPABASE_URL`/`SUPABASE_ANON_KEY`/`SUPABASE_JWT_SECRET`; not
  available locally, so Swagger end-to-end auth was simulated via the ASGI test client with a mocked identity store.
- **Single-worker in-memory persistence:** background tasks and cancellation apply to one worker process; no distributed checkpoints.
- **Not production-ready:** per README, local service is a development artifact; deployment and PostgreSQL persistence (M1/M2) are gated behind owner approvals.

## 9. Conclusion

NEXUS sub-agent orchestration is verified working: intent classification, permission-checked agent selection, multi-agent collaboration, role-based authorization,
result aggregation, and task persistence all function correctly. The single verified defect (classifier over-selecting FINN for weak-financial + fraud queries) is
fixed, and all routing scenarios across all four roles pass. Unauthorized agent execution is impossible.

## 10. FINN/ATLAS Boundary Remediation — 2026-12-16

### Root cause

The business analytics request contained `transaction volume`, and `transaction` was a weak
financial keyword. The classifier also treated `analyze` plus weak transaction context as
explicit FINN intent. This promoted an ATLAS-only business metrics request to FINN + ATLAS.
No secondary orchestrator, planner, router, or permission stage added FINN; the classifier
produced two candidates before planning.

### Exact correction

In `src/agents/nexus/classifier.py`, explicit FINN promotion now requires strong FINN keywords
or an explicit FINN action combined with financial/account context. A weak `transaction(s)`
signal is not sufficient to promote FINN. It remains a fallback for standalone transaction
history queries only when no fraud or business signal is present.

This preserves account, balance, spending, cash-flow, income, expense, and savings analysis
under FINN; revenue, merchant, customer growth, volume, and business performance under
ATLAS; and fraud investigations under SHERLOCK.

### Routing verification

| Request | Intent | Agents |
|---|---|---|
| Analyze monthly spending and personal cash flow | financial_intelligence | FINN |
| Analyze business revenue, merchant performance and customer growth | business_intelligence | ATLAS |
| Investigate suspicious transactions and fraud indicators | fraud_investigation | SHERLOCK |
| Analyze spending trends and investigate suspicious transactions | multi_domain | FINN + SHERLOCK |
| Analyze business revenue and investigate suspicious transactions | multi_domain | ATLAS + SHERLOCK |
| Analyze customer spending and business merchant performance | multi_domain | FINN + ATLAS |
| Analyze business revenue, spending patterns and fraud indicators | multi_domain | FINN + ATLAS + SHERLOCK |
| Explain how an AI transformer works | unrelated | none |

The exact long business request and exact previous SHERLOCK-only request both route
consistently through classifier, plan, selected agents, successful agents, and aggregation.

Synthetic fixtures demonstrate routing and permission behavior only. They do not establish
live data integration or production readiness.
