# PHASE 18.4.3.15 — Per-Agent Tool Execution Attribution Remediation Report

**Date:** 2026-12-22  
**Workspace:** `c:\Users\umesh\my projects\NEXUS agent`  
**Git Branch / Commit:** `main` @ `835c53e` (`chore: update NEXUS backend`)  
**Mode:** Local Remediation & Verification Only (Zero Google AI Studio edits, zero Supabase/Render changes, zero deployments, zero Git commits/pushes)

---

## Final Verdict

**PASS**

---

## 1. Workspace and Git Commit

- **Active Workspace:** `c:\Users\umesh\my projects\NEXUS agent` (NEXUS backend repository).
- **Current Branch & Commit:** `main` (`HEAD` = `835c53e`, `origin/main` = `835c53e`).
- **Working Tree:** Modified `src/orchestration/execution_manager.py`, `src/tools/gateway.py`; added `tests/phase18/test_phase18_4_3_15_per_agent_attribution.py` (plus untracked `PHASE18_4_3_13_ATLAS_TOOL_TELEMETRY_INVESTIGATION.md`).

---

## 2. Confirmed Root Cause

In [`src/tools/gateway.py`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/tools/gateway.py) (`ApprovedToolGateway._record_tool_event`) and [`src/orchestration/execution_manager.py`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/orchestration/execution_manager.py) (`ExecutionManager._record_agent_event`), `audit.record(...)` was called **without** passing the top-level `requesting_agent` and `requested_tool` parameters (leaving both as `None`).

Because the frontend timeline defaults `requesting_agent == null` to `'NEXUS'` when reading top-level audit fields, all `tool_invoked`, `tool_completed`, `agent_started`, `agent_completed`, `agent_skipped`, `agent_blocked`, and `agent_failed` events were displayed as `Agent: NEXUS` instead of the executing sub-agent (`FINN`, `SHERLOCK`, or `ATLAS`). In addition, tool lifecycle events lacked a unique `invocation_id` in `metadata`.

---

## 3. Files Modified

- [`src/tools/gateway.py`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/tools/gateway.py): Added `invocation_id` (`str(uuid4())`) to `metadata`, and populated top-level `requesting_agent=agent_ctx.agent.value` and `requested_tool=tool_name` in `ApprovedToolGateway._record_tool_event`.
- [`src/orchestration/execution_manager.py`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/orchestration/execution_manager.py): Populated top-level `requesting_agent=task.target_agent.value` in `ExecutionManager._record_agent_event`.
- [`tests/phase18/test_phase18_4_3_15_per_agent_attribution.py`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/phase18/test_phase18_4_3_15_per_agent_attribution.py): Added 12 regression tests (and wrapped 5 long lines to satisfy Ruff `E501`).

---

## 4. Before-and-After Lifecycle Event Metadata

- **Before (`ApprovedToolGateway._record_tool_event`):**
  - `requesting_agent`: `null` (rendered as `NEXUS` by clients checking top-level field)
  - `requested_tool`: `null`
  - `metadata`: `{"agent_name": "atlas", "tool_name": "get_merchant_analytics", "execution_status": "completed", "task_id": "..."}`
- **After:**
  - `requesting_agent`: `"atlas"` (or `"finn"` / `"sherlock"`)
  - `requested_tool`: `"get_merchant_analytics"`
  - `metadata`: `{"invocation_id": "<uuid>", "agent_name": "atlas", "tool_name": "get_merchant_analytics", "execution_status": "completed", "task_id": "..."}`

---

## 5. Agent Identity Propagation Fix

- `AgentExecutionContext.agent` (passed into `ApprovedToolGateway.invoke` per sub-agent coroutine) and `task.target_agent` (in `ExecutionManager._record_agent_event`) provide isolated, coroutine-safe sub-agent identity even during `asyncio.gather` parallel execution.
- Missing/invalid agent contexts fail closed without guessing or falling back to `NEXUS`.

---

## 6. Execution Aggregation Fix

- `ResultAggregator.aggregate()` (`src/validation/aggregator.py`) aggregates `successful_tool_count` and `failed_tool_count` from `SubAgentResponse` into `ExecutionMetrics`, and `AgentStatus` / `/events` consumers now receive unambiguous top-level `requesting_agent` + `requested_tool` alongside `metadata.invocation_id` without double-counting on repeated `/events` polls.

---

## 7. Agent-Selection Investigation

- Inspected [`src/agents/nexus/classifier.py`](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/nexus/classifier.py): `IntentClassifier.classify` triggers `FINN` when tokens match `_STRONG_FINANCIAL_KEYWORDS` (e.g., `"period"`, `"spending"`, `"balance"`) or `_EXPLICIT_FINANCIAL_ACTIONS` + `_FINANCIAL_CONTEXT_KEYWORDS`, `SHERLOCK` on `_FRAUD_KEYWORDS` (e.g., `"risk"`, `"anomaly"`, `"investigate"`), and `ATLAS` on `_BUSINESS_KEYWORDS` (e.g., `"merchant"`, `"revenue"`, `"segment"`, `"performance"`).
- A query containing both a business keyword and a financial/fraud keyword (e.g., `"period"` or `"risk"`) is deterministically classified as `multi_domain` with two candidate agents. Pure business analytics queries (e.g., `"Top merchant performance overview"`) classify as `business_intelligence` with `[AgentName.ATLAS]` only (`test_explicit_atlas_targeting_respected`).

---

## 8. Tests Added (`tests/phase18/test_phase18_4_3_15_per_agent_attribution.py` — 12 Tests)

1. `test_atlas_tool_events_attributed_to_atlas`
2. `test_finn_tool_events_attributed_to_finn`
3. `test_sherlock_tool_events_attributed_to_sherlock`
4. `test_successful_tool_calls_reflected_in_per_agent_success_counts`
5. `test_failed_tool_calls_reflected_in_per_agent_failure_counts`
6. `test_missing_agent_identity_handled_safely`
7. `test_concurrent_agents_do_not_cross_attribute_events`
8. `test_repeated_event_retrieval_does_not_double_count`
9. `test_explicit_atlas_targeting_respected`
10. `test_rbac_and_secret_redaction_remain_intact`
11. `test_synthetic_fixture_behaviour_unchanged`
12. `test_task_and_event_api_contracts_backward_compatible`

---

## 9. Verification Results (2026-12-22)

All checks ran after the final edit:
- **Phase 18.4.3.15 Regression Tests (`tests/phase18/test_phase18_4_3_15_per_agent_attribution.py`):** `12 passed, 0 failed`
- **Full Offline Pytest (`.venv\Scripts\python.exe -m pytest -q`):** `566 passed, 9 skipped, 1 warning in 46.83s` (0 failed; 9 skipped are pre-existing live PostgreSQL/Supabase/Redis tests gated on external credentials)
- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 105 source files`
- **Compileall & Diff Hygiene (`compileall`, `git diff --check`):** Passed (exit code `0`)
- **Secret Scan:** `0` credential/token/database-URI matches across modified and new files.

---

## 10. Security Review

- RBAC (`RISK_ANALYST`, `CUSTOMER`, `UNASSIGNED` denied `403`; `BUSINESS_ANALYST` restricted to `ATLAS`) and secret/JWT redaction remain intact.
- Synthetic fixture isolation (`ENABLE_LIVE_AGENT_DATA=false`) and read-only execution boundaries are preserved.

---

## 11. Remaining Limitations

- Hosted Render deployment (`835c53e`) does not include these local working-tree fixes until approved for commit, push, and Render redeploy.
- No live Supabase/PostgreSQL tests were executed (offline verification only).
