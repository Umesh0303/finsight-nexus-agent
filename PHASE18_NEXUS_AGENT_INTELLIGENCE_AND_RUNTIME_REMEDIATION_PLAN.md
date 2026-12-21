# PHASE 18 — NEXUS Agent Intelligence and Runtime Remediation Plan

**Plan Date:** 2026-12-20  
**Mode:** Read-only planning & architecture design (zero code, Render, Supabase, migration, or Git changes)  
**Baseline:** Phase 17 Audit (`PARTIALLY OPERATIONAL`)  
**Target State:** `FULLY OPERATIONAL` (after owner-approved local, database, and deployment execution)

---

## 1. Existing Architecture Assessment & Identified Gaps

| Area | Current State | Identified Gap |
|---|---|---|
| **Render Runtime** | Healthy in-memory (`200 OK` after cold start); `database_configured=false`, `gemini_configured=false`, `finsight_rag_configured=false`. | Non-durable in-memory storage; sleeps on Free tier; Phase 16.10–16.13 commits not yet deployed. |
| **Worker & Persistence** | API uses `asyncio.create_task` + `InMemoryTaskRepository`; [src/worker.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/worker.py) is idle. | Queued/running tasks are lost on restart; dual-execution contention risk if PG is enabled without disabling inline API `create_task`. |
| **Gemini LLM** | [GeminiLLMClient](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/integrations/gemini_client.py) implemented; `FinnAgent` wired. | `SherlockAgent` and `AtlasAgent` do **not** receive `llm_client` in [NexusOrchestrator](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/nexus/orchestrator.py#L96-L121); `GEMINI_API_KEY` unconfigured on Render. |
| **FINN / SHERLOCK Data** | Deterministic math/detectors over `synthetic_fixture` (`is_mock=True`). | `enable_live_agent_data=False`; `0003` `gw_*` functions not applied in Supabase (blocked on Queries 2–8). |
| **ATLAS Live Analytics** | `synthetic_fixture` works; live mode raises `501 UnsupportedLiveAnalyticsError`. | `public.merchant_metrics` and `public.customer_segments` do not exist in FinSight Supabase. |

---

## 2. Gemini Integration Plan (18.1)

- **Model & Configuration:** `gemini-2.5-flash` via `GeminiLLMClient` (`temperature=0.0`, `responseMimeType="application/json"`, `timeout_seconds=10.0`, `max_retries=1` on `429`/`5xx`/network errors), driven by `Settings.gemini_api_key` (`SecretStr`, never logged).
- **Prompt & Injection Boundary:** Retain `<UNTRUSTED_INPUT>` wrapping in `GeminiLLMClient.generate_structured` ([gemini_client.py:48-55](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/integrations/gemini_client.py#L48-L55)) with strict Pydantic `BaseModel` schema validation.
- **Hybrid Deterministic-First Routing:**
  - `FinancialIntentClassifier` ([finn/classifier.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/finn/classifier.py)), `FraudIntentClassifier` ([sherlock/classifier.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/classifier.py)), and `BusinessIntentClassifier` ([atlas/classifier.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/atlas/classifier.py)) run deterministic keyword classification **first** (0 ms, 0 tokens).
  - Gemini is invoked **only** when deterministic rules return `None` (ambiguous natural-language queries).
  - **Planned Code Fix:** Pass `llm_client=llm_client` to `SherlockAgent` and `AtlasAgent` in `NexusOrchestrator.__init__`.
- **Fallback & Integrity:** On `AppError`, validation error, or timeout, log `*_llm_intent_fallback` and fall back to `COMPREHENSIVE_REVIEW` / `COMPREHENSIVE_INVESTIGATION` / `GENERAL_BUSINESS_QUERY`. **LLMs never compute financial totals, override RBAC, or invent numbers**, and fallback never relabels synthetic data as live.

---

## 3. Agent Intelligence Review (18.2)

| Agent | Responsibilities & Intents | LLM vs Deterministic | Approved Tools (`ApprovedToolGateway`) | Phase 16 Role Access |
|---|---|---|---|---|
| **NEXUS** | Intent routing, parallel/sequential orchestration, `ResultAggregator`, `execution_trace` | Deterministic `IntentClassifier` + `TaskPlanner` + `AgentRouter` | Orchestration only | `ADMIN`, `BUSINESS_ANALYST` (`RISK_ANALYST`, `CUSTOMER`, `UNASSIGNED` -> `403`) |
| **FINN** | Account, spending, category, cash-flow, period comparison (`Decimal` math) | Gemini for ambiguous intent; deterministic `AccountAnalyzer`, `TransactionNormalizer`, `FinancialCalculator` | `get_customer_financial_profile`, `get_account_balances`, `get_transaction_history` | `ADMIN` only |
| **SHERLOCK** | Velocity, duplicate, baseline deviation, alert triage (`non-conclusive` risk scoring) | Gemini for ambiguous intent; deterministic `AnomalyDetector`, `RiskScorer` | `get_transaction_history`, `get_fraud_alerts`, `get_account_balances` | `ADMIN` only (`RISK_ANALYST` denied until row-level assignment exists) |
| **ATLAS** | Merchant performance, segment cohorts, volume, trends (aggregate-only, non-PII) | Gemini for ambiguous intent; deterministic `AtlasBusinessAnalyzer` | `get_merchant_analytics`, `get_customer_segmentation` | `ADMIN`, `BUSINESS_ANALYST` |

---

## 4. ATLAS Live Analytics Plan (18.3)

Because `public.merchant_metrics` and `public.customer_segments` do not exist in Supabase, define approved read-only aggregate contracts (not yet implemented in SQL):
1. **`merchant_metrics` Contract:**
   - **Source:** Read-only `agent_system.gw_get_merchant_analytics()` (or `SECURITY INVOKER` view) aggregating `public.merchants` (`merchant_id`, `merchant_name`, `category`) joined with `public.transactions` (`SUM(amount_inr) AS total_volume`, `COUNT(*) AS tx_count`), excluding all PII (`customer_id`, `account_id`).
   - **Authorization:** `ADMIN` and `BUSINESS_ANALYST` (`BUSINESS_SCOPE`), `SET TRANSACTION READ ONLY`.
2. **`customer_segments` Contract:**
   - **Source:** Read-only `agent_system.gw_get_customer_segments()` aggregating `public.customers.segment` and `public.transactions.amount_inr` (`segment_name`, `customer_count`, `avg_spend`), enforcing minimum cohort size (`HAVING COUNT(DISTINCT c.customer_id) >= 5`) and omitting `customer_id` for `BUSINESS_SCOPE`.
   - **Authorization:** `ADMIN` and `BUSINESS_ANALYST` (`BUSINESS_SCOPE`) via approved aggregate contract (no raw `customers` or `transactions` row access).

---

## 5. Durable Task Architecture (18.4)

- **Persistence:** Switch `PERSISTENCE_BACKEND="postgres"` using `PostgresTaskRepository` and `PostgresAuditRepository` (`agent_system.tasks`, `agent_system.audit_events`).
- **Queue & Locking:** `NexusBackgroundWorker` ([src/worker.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/worker.py)) claims `QUEUED` or lease-expired tasks atomically via `claim_next_task(worker_id, lease_seconds=30)` with monotonic `fencing_token`.
- **Duplicate Execution Prevention:** Add an explicit `TASK_EXECUTION_MODE` setting (`"inline"` vs `"worker"`) so when `PERSISTENCE_BACKEND="postgres"` and `TASK_EXECUTION_MODE="worker"`, `submit_agent_task` persists the `QUEUED` task without spawning `asyncio.create_task`, leaving execution exclusively to `NexusBackgroundWorker`.
- **Recovery & Shutdown:** Expired leases are reclaimed automatically on worker crash; stale workers fail closed on `StaleFencingTokenError`; `SIGINT`/`SIGTERM` triggers `worker.request_stop()` to drain in-flight tasks cleanly.

---

## 6. Real FinSight Data Integration & Data Flow (18.5)

- **Flow:** `FastAPI (User JWT)` -> `IdentityService` (`public.profiles` via `anon` key + JWT) -> `PostgresTaskRepository` (`agent_system.tasks`) -> `NexusBackgroundWorker` (`PostgresWorkerProfileReader`) -> `NexusOrchestrator` -> `ApprovedToolGateway` -> `PostgresReadOnlyToolSource` (`SET TRANSACTION READ ONLY`, `agent_system.gw_*` `SECURITY DEFINER` with fixed `search_path`, non-superuser `NOBYPASSRLS` role).
- **Matrix Enforcement:** `ADMIN` reads approved `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`; `BUSINESS_ANALYST` reads `merchants` + approved `ATLAS` aggregates only; `RISK_ANALYST`, `CUSTOMER`, `UNASSIGNED`, and anonymous remain denied (`403`/`401`). Zero `service_role` in Python.

---

## 7. Prioritized Implementation Roadmap & Acceptance Criteria (18.6)

1. **Local Code Changes (Requires Approval):**
   - Wire `llm_client=llm_client` to `SherlockAgent` and `AtlasAgent` in `NexusOrchestrator.__init__`.
   - Add `TASK_EXECUTION_MODE` (`inline` | `worker`) to prevent API/worker contention in Postgres mode.
   - Implement `PostgresReadOnlyToolSource` `ATLAS` aggregate gateway methods once SQL contracts are approved.
2. **Local Automated & Integration Tests:**
   - Unit tests for `SherlockAgent`/`AtlasAgent` Gemini fallback, `TASK_EXECUTION_MODE="worker"`, and `ATLAS` aggregate schemas.
   - Disposable PostgreSQL 18.6 integration tests for `NexusBackgroundWorker` lease recovery + `gw_*` functions.
3. **Database-Dependent Work (Blocked on Owner):**
   - Execute Supabase Queries 2–8 (`PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql`).
   - Apply M1/M2/M3 migrations (`0001`–`0003`) + approved `ATLAS` aggregate functions.
4. **Environment Configuration & Staging Deployment:**
   - Configure `GEMINI_API_KEY`, `PERSISTENCE_BACKEND=postgres`, `TASK_EXECUTION_MODE=worker`, and `ENABLE_LIVE_AGENT_DATA=true` on Render staging + deploy standalone worker service.
5. **Production-Readiness Acceptance Criteria:**
   - `/api/v1/ready` reports `database_configured=true` and `gemini_configured=true`.
   - Tasks survive API restart and complete via `NexusBackgroundWorker` with real `supabase_postgres` `data_sources` (`contains_mock_data=false`) for `ADMIN`, while `RISK_ANALYST`/`CUSTOMER`/`UNASSIGNED` remain `403`.
