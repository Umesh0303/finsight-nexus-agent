# PHASE 17 — NEXUS Runtime and Live Integration Audit

**Audit Date:** 2026-12-20  
**Mode:** Read-only investigation & endpoint probing (no code, Render, Supabase, migration, or Git modifications)  
**Updated Operational Verdict:** **`PARTIALLY OPERATIONAL`** *(Render staging is awake and healthy in-memory, and NEXUS LangGraph orchestration executes deterministically; however, Render runs with `database_configured=false`, `gemini_configured=false`, `finsight_rag_configured=false`, `synthetic_fixture` data only, and no durable worker).*

---

## 1. Render Availability & Runtime Findings (Phase 17.1)
- **Live Render Probes (70s wake timeout):**
  - `GET https://finsight-nexus-agent.onrender.com/api/v1/health` -> **`200 OK`** (`1368 ms` once awake): `{"status":"ok","service":"FinSight AI Multi-Agent Service","version":"0.1.0","environment":"staging"}`
  - `GET https://finsight-nexus-agent.onrender.com/api/v1/ready` -> **`200 OK`**: `{"status":"ready","service":"FinSight AI Multi-Agent Service","version":"0.1.0","environment":"staging","checks":{"configuration_valid":true,"supabase_auth_configured":true,"database_configured":false,"gemini_configured":false,"finsight_rag_configured":false}}`
- **Root Cause of Earlier 15s Timeout:** Render Free tier container sleep/cold-start latency (>15s on first request), not a broken `Dockerfile` or port binding.
- **Deployment Config ([Dockerfile](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/Dockerfile)):** `python:3.12-slim`, non-root `appuser`, `EXPOSE 8000`, `CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]`.

## 2. Local Runtime Findings
- Local FastAPI (`http://127.0.0.1:8000`) is not running (`Unable to connect to the remote server`), while in-process FastAPI (`create_app`) executes the full task lifecycle cleanly.

## 3. Worker Architecture & Task Persistence (Phase 17.2)
- **Current Staging Mode (`PERSISTENCE_BACKEND="memory"`):**
  - `submit_agent_task` ([src/api/v1/tasks.py:296](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L296)) schedules `asyncio.create_task(_execute_task_in_background(...))` backed by `InMemoryTaskRepository`.
  - **Durability:** Tasks are **NOT durable**; queued or running tasks are **lost on API restart or Render Free spin-down**.
- **Standalone Durable Worker ([src/worker.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/worker.py)):**
  - `NexusBackgroundWorker` requires `PERSISTENCE_BACKEND="postgres"` and is **not running**.
  - Implements lease-based `claim_next_task(worker_id, lease_seconds=30)`, fencing-token writes (`complete_task_with_fencing`, `StaleFencingTokenError`), and `PostgresWorkerProfileReader` (`agent_system.read_user_profile_status(UUID)`).
  - **Architecture Note:** When `PERSISTENCE_BACKEND="postgres"` is later enabled, API-process `asyncio.create_task` and `NexusBackgroundWorker` both contend for `QUEUED` tasks (protected by `expected_status=TaskStatus.QUEUED` / lease claiming, though disabling inline `asyncio.create_task` in worker mode is cleaner).

## 4. Gemini LLM Integration Audit (Phase 17.3)
- `GeminiLLMClient` ([src/integrations/gemini_client.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/integrations/gemini_client.py)) implements structured JSON generation (`generate_structured`) with prompt-injection boundaries and fail-closed `AppError` handling.
- **Finding — Sub-Agent Wiring Gap ([src/agents/nexus/orchestrator.py:72-122](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/nexus/orchestrator.py#L72-L122)):**
  - `FinnAgent` receives `llm_client=llm_client` (`lines 94, 119`).
  - **`SherlockAgent` and `AtlasAgent` do NOT receive `llm_client=llm_client`** from `NexusOrchestrator.__init__` (`lines 96-114, 120-121`), so they always use deterministic keyword classification even when `GEMINI_API_KEY` is set.
  - On Render staging, `gemini_configured=false`, so all agents use deterministic rules.

## 5. Supabase & Financial Data Integration Audit (Phase 17.4)
- **Current State:** `database_configured=false`, `enable_live_agent_data=False`; `agent_system` migrations `0001`–`0003` are not applied remotely (blocked on Supabase Queries 2–8).
- **Live-Mode Readiness ([src/data_access/live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py)):**
  - Enforces `SET TRANSACTION READ ONLY` and restricts raw `gw_*` tools to `ADMIN` only (`_validate_actor_identity`, lines 66-86).
  - `ATLAS` live tools (`get_merchant_analytics`, `get_customer_segmentation`) raise **`501 UnsupportedLiveAnalyticsError`** because `public.merchant_metrics` and `public.customer_segments` do not exist in FinSight Supabase.
  - `FINN` live `get_account_balances` reflects that `public.accounts` has no `balance` column.

## 6. Agent-by-Agent & Synthetic-vs-Real Classification (Phase 17.5)

| Component | Status | Data Source | Execution Classification |
|---|---|---|---|
| **NEXUS** (`NexusOrchestrator`) | Implemented | N/A (orchestration) | **Real** LangGraph routing & aggregation |
| **FINN** (`FinnAgent`) | Implemented | `synthetic_fixture` (`is_mock=True`) | **Real** `Decimal` math over **synthetic** fixtures |
| **SHERLOCK** (`SherlockAgent`) | Implemented | `synthetic_fixture` (`is_mock=True`) | **Real** anomaly/risk scoring over **synthetic** fixtures |
| **ATLAS** (`AtlasAgent`) | Implemented | `synthetic_fixture` (`is_mock=True`) | **Real** analytics over **synthetic** fixtures (`501` in live mode) |
| **HITL Actions** (`actions.py`) | Implemented | `MockActionAdapter` (`is_mock=True`) | **Mock-only** (no real financial writes) |
| **Gemini / FinSight RAG** | Implemented | Unconfigured on Render (`false`) | **Unavailable** in current staging env |

Results accurately label `"synthetic_fixture"` in `data_sources` and `contains_mock_data=True` via `ExecutionManager` ([src/orchestration/execution_manager.py:195-196](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/orchestration/execution_manager.py#L195-L196)).

## 7. Security Findings, Blocking Issues & Recommended Sequence
1. **Security (Verified):** Phase 16 matrix enforced (`RISK_ANALYST`, `CUSTOMER`, `UNASSIGNED` receive `403`; `BUSINESS_ANALYST` `ATLAS` only; `ADMIN` read-only; no `service_role` in Python runtime). Note: Render staging still needs redeployment with Phase 16.10–16.13 commits once approved.
2. **Blocking Issues:**
   - Missing Supabase Queries 2–8 evidence blocking M1/M2/M3 migrations.
   - Missing approved Supabase views/contracts for `ATLAS` live analytics (`merchant_metrics`, `customer_segments`).
   - `GEMINI_API_KEY` and `PERSISTENCE_BACKEND=postgres` not configured on Render.
3. **Recommended Sequence (After Owner Approval):**
   1. Complete Supabase Queries 2–8 & apply `agent_system` migrations `0001`–`0003`.
   2. Pass `llm_client=llm_client` to `SherlockAgent` and `AtlasAgent` in `NexusOrchestrator.__init__`.
   3. Deploy Phase 16.10–16.13 NEXUS backend + `worker.py` with `PERSISTENCE_BACKEND=postgres`.
   4. Enable `enable_live_agent_data=True` for `ADMIN` read-only financial queries (`FINN`/`SHERLOCK`) and design approved `ATLAS` aggregate views.

**Updated Operational Verdict:** **`PARTIALLY OPERATIONAL`**
