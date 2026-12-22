# Phase 18.4.3.1 — Multi-Agent Actual Tool Execution Audit

**Audit Mode:** Strictly Read-Only (Zero edits to source, SQL, migrations, tests, or frontend; zero deployments, remote DB queries, or Git commits/pushes)  
**Target Tasks:** `3890e2a8-1f7d-4df1-8754-8fad09ff22a5` and `6cc6948a-2ed4-4133-8821-d4bb4a5dd08b`

---

## 1. Executive Verdict

**VERDICT: NO — NOT ALL THREE SUB-AGENTS EXECUTED THEIR REGISTERED TOOLS.**

For both `3890e2a8-1f7d-4df1-8754-8fad09ff22a5` and `6cc6948a-2ed4-4133-8821-d4bb4a5dd08b`:
- **ATLAS** genuinely invoked both of its registered tools (`get_merchant_analytics` and `get_customer_segmentation`) through `ApprovedToolGateway` against `SyntheticAtlasFixtureSource` (`confidence = 0.80`).
- **FINN** and **SHERLOCK** were instantiated and their `execute()` methods were called by `ExecutionManager`, **but neither invoked any registered tool** because `task.customer_id` was `None`. Both returned early with `execution_status="success"`, `findings=[]`, and `confidence=0.0`.
- The task-level **`Completed` status** and **`27%` confidence** (`(0.0 + 0.0 + 0.80) / 3 = 0.2667`) reflect **orchestration & synthesis completion**, **not** successful tool execution across all three agents.

---

## 2. Backend Execution Trace (Both Task IDs)

| Stage | Source File & Function | Behavior Observed |
|---|---|---|
| 1. Task Submission | `src/api/v1/tasks.py:271-334` (`submit_agent_task`) | Persists task (`TaskStatus.PENDING`), records `AuditEventType.TASK_SUBMITTED` with `metadata={"task_id": ...}`, and dispatches `_execute_task_in_background` (`task_execution_mode="inline"`). |
| 2. Intent Classification | `src/agents/nexus/orchestrator.py:137-166` (`run_task`) -> `IntentClassifier` | Classifies multi-domain query (`multi_domain`). |
| 3. Agent Selection | `TaskPlanner` + `AgentRouter` | Selects `finn`, `sherlock`, and `atlas` for an `admin` caller (`execution_strategy="parallel"`). |
| 4. Parallel Dispatch | `src/orchestration/execution_manager.py:55-68` (`execute_plan`) | Dispatches `FinnAgent.execute`, `SherlockAgent.execute`, and `AtlasAgent.execute` concurrently. |
| 5. Agent Execution & Tool Invocation | `src/agents/finn/agent.py`, `src/agents/sherlock/agent.py`, `src/agents/atlas/agent.py` | FINN and SHERLOCK short-circuit on `task.customer_id is None` without calling `ApprovedToolGateway`. ATLAS calls `fetch_merchant_analytics` & `fetch_customer_segmentation` via `ApprovedToolGateway.invoke`. |
| 6. Result Synthesis | `src/validation/aggregator.py:34-100` (`ResultAggregator.aggregate`) | Combines responses: `successful_agents=[finn, sherlock, atlas]`, `failed_agents=[]`, `confidence=(0.0+0.0+0.80)/3 = 0.27`, `status=completed`. |
| 7. Completion & Events | `src/api/v1/tasks.py:185-193, 434-462` (`get_agent_task_events`) | Records `TASK_COMPLETED` with `metadata={"task_id": ...}`; `/events` filters by `metadata["task_id"]`. |

---

## 3. FINN Verification

- **Instantiated?** Yes (`src/agents/nexus/orchestrator.py:121-124`, default `GatewayFinancialDataProvider` with `SyntheticFinancialFixtureSource` when `enable_live_agent_data=False`).
- **`execute()` called?** Yes (`src/agents/finn/agent.py:56-90`).
- **Tool selected / invoked?** **None.** At `src/agents/finn/agent.py:72-90`, `if task.customer_id is None:` immediately returns `SubAgentResponse(execution_status="success", findings=[], metrics={}, confidence=0.0, limitations=["No customer_id was provided; FINN cannot retrieve customer-scoped financial records..."])`.
- **Used in synthesis?** Only its `0.0` confidence and limitation string were aggregated.
- **Actual status:** **Instantiated and `execute()` ran, but tool invocation was skipped due to missing `customer_id`** (misleadingly reported as `execution_status="success"`).

---

## 4. SHERLOCK Verification

- **Instantiated?** Yes (`src/agents/nexus/orchestrator.py:125-128`).
- **`execute()` called?** Yes (`src/agents/sherlock/agent.py:59-98`).
- **Tool selected / invoked?** **None.** At `src/agents/sherlock/agent.py:78-98`, `if task.customer_id is None:` immediately returns `SubAgentResponse(execution_status="success", findings=[], metrics={}, confidence=0.0, limitations=["No customer_id was provided; SHERLOCK cannot retrieve customer-scoped records..."])`.
- **Used in synthesis?** Only its `0.0` confidence, recommendation, and limitation string were aggregated.
- **Actual status:** **Instantiated and `execute()` ran, but tool invocation was skipped due to missing `customer_id`** (misleadingly reported as `execution_status="success"`).

---

## 5. ATLAS Verification

- **Instantiated?** Yes (`src/agents/nexus/orchestrator.py:129-132`, default `GatewayAtlasDataProvider` with `SyntheticAtlasFixtureSource`).
- **`execute()` called?** Yes (`src/agents/atlas/agent.py:44-100`).
- **Exact tools selected & invoked:**
  1. `get_merchant_analytics` (`src/agents/atlas/data_provider.py:131-147`) via `ApprovedToolGateway.invoke(CustomerDataRequest(tool_name="get_merchant_analytics", operation=ToolOperation.AGGREGATE, customer_ids=(), requested_fields=("merchant_id", "merchant_name", "category", "total_volume", "tx_count"), ...))` -> `SyntheticAtlasFixtureSource.fetch_merchant_analytics` (`data_provider.py:47-72`).
  2. `get_customer_segmentation` (`src/agents/atlas/data_provider.py:149-169`) via `ApprovedToolGateway.invoke(CustomerDataRequest(tool_name="get_customer_segmentation", operation=ToolOperation.AGGREGATE, customer_ids=(), requested_fields=("segment_name", "customer_count", "avg_spend"), ...))` -> `SyntheticAtlasFixtureSource.fetch_customer_segmentation` (`data_provider.py:74-96`).
- **Used in synthesis?** Yes (`Fresh Market Co`, `everyday_essentials`, `148500.00` volume, `1920` tx, `confidence=0.80`).
- **Actual status:** **Executed registered tools against synthetic fixtures (`is_mock=True`)**.

---

## 6. Repeated Fixture-Result Investigation

Both `3890e2a8-1f7d-4df1-8754-8fad09ff22a5` and `6cc6948a-2ed4-4133-8821-d4bb4a5dd08b` returned identical `Fresh Market Co` / `everyday_essentials` findings, `148500.00` volume, `1920` tx count, recommendations, limitations, and `27%` confidence because:
1. Staging runs with `enable_live_agent_data=False`, so `NexusOrchestrator` wires `SyntheticAtlasFixtureSource` (`src/agents/atlas/data_provider.py:44-97`), which returns hardcoded deterministic fixture lists regardless of query text.
2. Neither task supplied `customer_id`, so FINN and SHERLOCK both contributed `0.0` confidence and ATLAS contributed `0.80`, yielding `(0.0 + 0.0 + 0.80) / 3 = 0.27` (`27%`).
3. This is **expected deterministic synthetic-fixture behavior**, not caching or a crash.

---

## 7. Audit Event & Frontend Observability Gaps

- **Why only `task_submitted` and `task_completed` appear in `/events`:**
  - `AuditEventType` (`src/audit/models.py:21-52`) defines `TASK_SUBMITTED`, `TASK_COMPLETED`, `TASK_FAILED`, `TASK_CANCELLED`, `AGENT_INVOCATION_ALLOWED/DENIED`, and `TOOL_AUTHORIZATION_ALLOWED/DENIED`, **but does NOT define `agent_started`, `agent_completed`, `agent_skipped`, `tool_invoked`, `tool_completed`, or `tool_failed`**.
  - `GET /api/v1/agent/tasks/{task_id}/events` (`src/api/v1/tasks.py:451-455`) filters `audit_service.list_events()` strictly by `event.metadata.get("task_id") == str(task_id)`. Only `submit_agent_task` (`tasks.py:293-303`) and `_execute_task_in_background` (`tasks.py:185-193`) attach `task_id` to audit metadata; `PermissionEngine` tool authorization events do not carry `task_id`.
- **Frontend Gap:** Because `ResultAggregator` places `finn` and `sherlock` into `successful_agents` even when they skipped tool calls (`customer_id is None`), and `/events` exposes no per-agent or per-tool lifecycle events, the frontend `Completed` badge cannot distinguish `tool_completed` from `agent_skipped`.

---

## 8. Classification Summary

| Area | Classification | Reason |
|---|---|---|
| Orchestrator routing & parallel dispatch | **PASS** | `NexusOrchestrator` and `ExecutionManager` correctly classified, authorized, and dispatched all 3 agents. |
| ATLAS tool invocation | **PASS (Synthetic)** | Invoked `get_merchant_analytics` & `get_customer_segmentation` via `ApprovedToolGateway` (`SyntheticAtlasFixtureSource`). |
| FINN & SHERLOCK tool invocation (when `customer_id is None`) | **FAIL (Misleading Status)** | Both skipped all tool calls yet returned `execution_status="success"` and appeared in `successful_agents`. |
| Task-scoped agent/tool observability (`/events`) | **FAIL** | No `agent_started`/`agent_completed`/`agent_skipped`/`tool_invoked`/`tool_completed`/`tool_failed` events or `task_id` correlation on tool-gateway audit events. |
| Frontend execution-status granularity | **PARTIAL** | Displays high-level `Completed` task status accurately, but cannot distinguish skipped sub-agents from tool-executed sub-agents. |

---

## 9. Recommended Remediation Phases

1. **Sub-Agent `skipped` Status Semantics:** Return `execution_status="skipped"` (or `"partial"`) instead of `"success"` when FINN/SHERLOCK short-circuit on missing `customer_id`, and exclude skipped agents from `successful_agents` (or surface `skipped_agents` in `OrchestratorExecutionTrace`).
2. **Task-Scoped Agent & Tool Audit Events:** Add `agent_started`, `agent_completed`, `agent_skipped`, `tool_invoked`, `tool_completed`, and `tool_failed` to `AuditEventType` and propagate `task_id` in `metadata` so `/api/v1/agent/tasks/{task_id}/events` reports real per-agent/per-tool execution.
3. **Live ATLAS & Database Enablement (Post-Phase 18.4.1):** Wire `PostgresAtlasToolSource` (using `READ WRITE` UoW for `0005` `gw_get_*` budget/audit) once staging prerequisites and owner approval are complete.
