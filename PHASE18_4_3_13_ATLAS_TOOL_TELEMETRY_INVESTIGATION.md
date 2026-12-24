# PHASE 18.4.3.13 — ATLAS Tool Execution Telemetry Investigation Report

**Date:** 2026-12-22  
**Investigated Task ID:** `f11357ae-a12b-401e-80a3-994d89b22fc5`  
**Mode:** Read-Only Root-Cause Investigation (No code edits, no Supabase/Render changes, no deployments, no commits/pushes)

---

## Final Verdict

**FIX REQUIRED** *(Deployment synchronization to `7626b6a` + optional defensive `agent_details` exposure in `/result`)*

---

## 1. Root Cause

There are **two contributing causes** explaining why hosted task `f11357ae-a12b-401e-80a3-994d89b22fc5` produced ATLAS synthetic findings (`Merchant volume: 305001.25`, `Merchant transaction count: 5480`, `atlas://synthetic_fixture/merchants/3`, `atlas://synthetic_fixture/segments/3`) while the frontend displayed `Agent status: completed`, `Tool invocations: 0`, `Successful tools: 0`, `Failed tools: 0`:

1. **Primary Root Cause — Hosted Render Deployment Drift (`efecd79` vs `7626b6a`):**
   - Verified via `git show efecd79:src/tools/gateway.py` and `git show efecd79:src/validation/aggregator.py`: prior to commit `7626b6a` (Phase 18.4.3.2), `ApprovedToolGateway` did **not** have `_ACTIVE_TASK_ID` or emit `tool_invoked` / `tool_completed` / `tool_failed` events, and `ResultAggregator` did **not** emit `execution_metrics` (`successful_tool_count`, `failed_tool_count`).
   - Consequently, a Render instance running `efecd79` (or earlier) still executes `ATLAS` through `SyntheticAtlasFixtureSource` and returns `successful_agents: ["atlas"]` (`Agent status: completed`), but returns **zero** `tool_invoked` / `tool_completed` events in `/events` and **no** `execution_metrics` in `/result`, causing the Phase 18.4.3.4 frontend to display `0` tool invocations.
2. **Secondary Architectural Gap in `7626b6a` (`AggregatedTaskResult` + `list_events(limit=200)`):**
   - Even in `7626b6a`, [`AggregatedTaskResult`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/nexus/schemas.py) exposes aggregate `execution_metrics` counts (`successful_tool_count`, `failed_tool_count`) but does **not** include per-agent `invoked_tools` / `skip_or_block_reason` details in `GET /api/v1/agent/tasks/{task_id}/result`.
   - Per-agent tool lists on the frontend (`deriveAgentExecutionSummaries` in `nexusApi.ts`) therefore depend solely on `GET /api/v1/agent/tasks/{task_id}/events` (`src/api/v1/tasks.py:460`), which filters only the most recent `limit=200` global audit events (`audit_service.list_events(user_id=user_filter, limit=200)`). If Render is on `efecd79` or if global audit traffic pushes a task's events past the 200-event window, per-agent tool lists fall back to `0`.
   - *(Note: `Action status: Not Verified` is expected for read-only NEXUS tasks because no mutating action is proposed or verified.)*

---

## 2. ATLAS Execution Flow

1. [`NexusOrchestrator`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/nexus/orchestrator.py) constructs `AtlasAgent` with `GatewayAtlasDataProvider(permission_engine=permission_engine)` (`data_source="synthetic_fixture"`, `is_mock=True` when `enable_live_agent_data=False`).
2. [`AtlasAgent.execute`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/atlas/agent.py#L46-L103) calls `self.analyze(...)`, which calls:
   - `self._provider.fetch_merchant_analytics(identity=identity, agent_ctx=agent_ctx)`
   - `self._provider.fetch_customer_segmentation(identity=identity, agent_ctx=agent_ctx)`
3. [`GatewayAtlasDataProvider`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/atlas/data_provider.py#L97-L170) routes **both** calls through [`ApprovedToolGateway.invoke`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/tools/gateway.py#L75-L146) using `PermissionEngine.execute_authorized(...)`.
4. `AtlasBusinessAnalyzer` computes `total_volume = 305001.25` (`148500.00 + 64200.50 + 92300.75`) and `tx_count = 5480` (`1920 + 3150 + 410`) from the 3 synthetic merchants and 3 segments, producing `atlas://synthetic_fixture/merchants/3` and `atlas://synthetic_fixture/segments/3`.

---

## 3. Registered Tools Actually Called

ATLAS **does** call its two registered tools through `ApprovedToolGateway` (it does **not** bypass the gateway to read fixtures directly):
1. `get_merchant_analytics` -> `SyntheticAtlasFixtureSource.fetch_merchant_analytics`
2. `get_customer_segmentation` -> `SyntheticAtlasFixtureSource.fetch_customer_segmentation`

---

## 4. Synthetic Fixture Access Behaviour

- `SyntheticAtlasFixtureSource` (`src/agents/atlas/data_provider.py:48-94`) is registered as the `tool_registry` inside `GatewayAtlasDataProvider`, so synthetic fixture calls go through `ApprovedToolGateway.invoke` and `PermissionEngine.execute_authorized` identically to live PostgreSQL tools.
- In `7626b6a`, `ApprovedToolGateway.invoke` emits `TOOL_INVOKED` and `TOOL_COMPLETED` for synthetic fixture calls too (verified in [`PHASE18_4_3_3_BACKEND_RUNTIME_VERIFICATION_REPORT.md`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE18_4_3_3_BACKEND_RUNTIME_VERIFICATION_REPORT.md), where `ATLAS` produced `successful_tool_count=2` and `tool_invoked`/`tool_completed` events).

---

## 5. Missing or Incorrectly Propagated Events

- **On `efecd79` (pre-18.4.3.2):** `ApprovedToolGateway` only relied on `PermissionEngine.authorize_data_request` (`DATA_ACCESS_REQUESTED` / `DATA_ACCESS_APPROVED`), which did **not** attach `metadata["task_id"]`. Therefore `get_agent_task_events` (`str(event.metadata.get("task_id", "")) == task_id_str`) filtered them out, returning zero tool events.
- **On `7626b6a`:**
  - `ExecutionManager` binds `_ACTIVE_TASK_ID` (`bind_active_task_id(task_id)`), and `ApprovedToolGateway._record_tool_event` records `TOOL_INVOKED`, `TOOL_COMPLETED`, and `TOOL_FAILED` with `metadata.task_id`, `metadata.agent_name`, and `metadata.tool_name`.
  - **Remaining propagation gap in `src/api/v1/tasks.py:460`:** `audit_service.list_events(user_id=user_filter, limit=200)` fetches only the latest 200 global events before filtering by `task_id` in Python.
  - **Remaining serialization gap in `src/orchestration/execution_manager.py:192-207`:** `ExecutionManager._execute_envelope` drops `invoked_tools`, `successful_tool_count`, `failed_tool_count`, and `skip_or_block_reason` when mapping `SubAgentResponse` to `AgentResponseEnvelope` (though `ResultAggregator` uses `SubAgentResponse` for `execution_metrics`, `AggregatedTaskResult` omits per-agent tool details).

---

## 6. Local (`7626b6a`) vs Hosted (`efecd79`) Differences

| Capability | Local `7626b6a` (Verified in 18.4.3.3) | Hosted Render `efecd79` (Observed in `f11357ae...`) |
|---|---|---|
| `ATLAS` `tool_invoked` / `tool_completed` events in `/events` | Present (2 tools, 4 tool events) | Absent (no `_ACTIVE_TASK_ID` / `_record_tool_event`) |
| `execution_metrics` in `/result` | Present (`successful_tool_count: 2`) | Absent |
| `partial` / `blocked` task statuses | Supported | Absent |

---

## 7. Recommended Minimal Remediation

1. **Deploy `7626b6a` to Render Staging** (as prepared in [`PHASE18_4_3_9_RENDER_STAGING_PREPARATION_REPORT.md`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE18_4_3_9_RENDER_STAGING_PREPARATION_REPORT.md)) so the hosted backend emits `tool_invoked`/`tool_completed` events and `execution_metrics`.
2. **Optional Hardening (if desired before/after deploy):**
   - Pass `task_id` filter (or higher `limit`) into `audit_service.list_events(...)` in `src/api/v1/tasks.py:460` so older tasks do not lose events after 200 global audit entries.
   - Propagate `invoked_tools`, `successful_tool_count`, `failed_tool_count`, and `skip_or_block_reason` in `AgentResponseEnvelope` / `AggregatedTaskResult` so `/result` is self-contained even if `/events` is truncated.

---

## 8. Tests Required

1. Verify `GET /api/v1/agent/tasks/{task_id}/events` returns `tool_invoked` and `tool_completed` for `ATLAS` (`get_merchant_analytics`, `get_customer_segmentation`) even when `FINN` and `SHERLOCK` are skipped (`customer_id=None`). *(Already covered locally in `tests/phase18/test_phase18_4_3_2_execution_observability.py`.)*
2. Verify `GET /api/v1/agent/tasks/{task_id}/events` still returns all events for a task after >200 subsequent unrelated audit events are recorded.
3. Verify hosted Render `/api/v1/agent/tasks/{task_id}/result` returns `execution_metrics.successful_tool_count == 2` for an `ATLAS`-only or `PARTIAL` task after deploying `7626b6a`.
