# PHASE 8 — STEP 2: INDEPENDENT SECURITY AND ARCHITECTURE AUDIT REPORT

**Audit Target:** Phase 8 Step 2 — Deterministic Decision Engine  
**Baseline Commits:** `ee84ee78552c41fbcfa3c6bee389434ea23f50c1`, `364fb6ec8ac598c11aa8fbf0be03106e7c1f880a`  
**Audit Mode:** Read-only independent review (no source or test files modified)  
**Final Recommendation:** **NOT APPROVED** (3 Medium findings require remediation before Step 2 approval)

---

## 1. Executive Summary

The Phase 8 Step 2 implementation establishes a clean, frozen Pydantic v2 schema contract (`DecisionRequest`, `DecisionResult`, `DecisionStatus`, `DecisionReason`, `DecisionEvidence`, `RejectedAlternative`, `ConfidenceAssessment`) and a deterministic rule pipeline in `DeterministicDecisionEngine` (`src/agents/nexus/decision_engine.py`) that reuses `IdentityContext`, `ROLE_TO_SCOPE`, `ALLOWLISTED_ACTION_CATALOG`, `RESTRICTED_ACTION_DENYLIST`, and `AggregatedTaskResult` without delegating authorization to an LLM.

However, independent code inspection identified **three Medium-severity defects** (`MED-01`, `MED-02`, `MED-03`) and **two Low-severity findings** (`LOW-01`, `LOW-02`) involving untrusted `requested_action_hint` justification bypass, negated-phrase false positives/false negatives in substring matching, and incomplete source-agent provenance validation on `findings`. Remediation of the three Medium findings and their corresponding regression tests is recommended before approving Step 2.

---

## 2. Files Inspected

- `src/agents/nexus/decision_engine.py` (lines 1–771)
- `src/agents/nexus/__init__.py` (lines 1–47)
- `tests/phase8/test_step2_decision_engine.py` (lines 1–449)
- `docs/PHASE_8_STEP_2_IMPLEMENTATION_REPORT.md` (lines 1–62)
- `src/approvals/catalog.py` (lines 1–299)
- `src/approvals/schemas.py` & `src/execution/schemas.py` (Step 1 contracts)
- `src/identity/models.py`, `src/permissions/controller.py`, `src/validation/aggregator.py` (Phases 2 & 7)

---

## 3. Findings

### MED-01 — Untrusted `requested_action_hint` Can Force `ACTION_JUSTIFIED` on Benign Findings
- **Severity:** Medium
- **Location:** `src/agents/nexus/decision_engine.py#L491-L496`
- **Details:** When `request.requested_action_hint` is an allowlisted `ActionType`, `DeterministicDecisionEngine.evaluate` bypasses `self._select_candidate_actions(agg, dedup_findings)` entirely:
  ```python
  candidates = (
      [hint_action]
      if hint_action is not None
      else self._select_candidate_actions(agg, dedup_findings)
  )
  ```
  As long as `evidence_references` is non-empty and `overall_confidence >= min_confidence_threshold`, any allowlisted hint whose `source_agents` includes a `successful_agent` will produce `DecisionStatus.ACTION_JUSTIFIED`—even when the findings explicitly state no anomalies or risk.
- **Reproduction Scenario:**
  1. `FINN` returns `"Normal activity with no anomalies observed."` (`confidence=0.90`, `evidence_references=[{"source_agent": "finn", "reference": "acct-1"}]`).
  2. Caller/planner passes `requested_action_hint="escalate_account_review"` (since `AgentName.FINN` is in `ESCALATE_ACCOUNT_REVIEW.source_agents`).
  3. `evaluate()` returns `DecisionStatus.ACTION_JUSTIFIED` with `selected_action_type=ActionType.ESCALATE_ACCOUNT_REVIEW` instead of `NO_ACTION_REQUIRED`.
- **Remediation Guidance:** Treat `requested_action_hint` only as a filter/preference over deterministically justified candidates (or require explicit evidence/metric justification matching the hinted action), never as a standalone override of `_select_candidate_actions`.

### MED-02 — Naive Substring Keyword Matching Causes False Positives and False Negatives
- **Severity:** Medium
- **Location:** `src/agents/nexus/decision_engine.py#L31-L50`, `#L407-L444`, `#L624-L675`
- **Details:** Both limitation gates (`_BLOCKING_CONFLICT_KEYWORDS`, `_BLOCKING_INSUFFICIENT_KEYWORDS`) and action triggers (`_select_candidate_actions`) rely on unanchored substring checks (`"fraud case" in combined_text`, `"velocity" in combined_text`, `"missing" in lim_text`, `"conflict" in lim_text`).
- **Reproduction Scenarios:**
  1. **False-Positive Action:** `SHERLOCK` reports `"No fraud case warranted; velocity is within normal baseline."` with `risk_score="12.00"`. Because `"no anomalies"` is not matched, `"fraud case"` and `"velocity"` trigger `CREATE_FRAUD_CASE` and `FLAG_TRANSACTION_FOR_REVIEW`.
  2. **False-Positive Block:** `FINN` reports limitation `"No missing transactions or conflicting balances detected."` Substrings `"missing"` and `"conflict"` force `CONFLICTING_EVIDENCE`.
- **Remediation Guidance:** Exclude negated contexts (or prefer structured risk/metric signals over bare substrings) and ensure negated limitations do not trigger blocking gates.

### MED-03 — Incomplete Source-Agent Provenance Validation on `findings`
- **Severity:** Medium
- **Location:** `src/agents/nexus/decision_engine.py#L608-L617`
- **Details:** `_find_unknown_agents` checks:
  ```python
  for item in agg.findings:
      src = item.get("source_agent")
      if isinstance(src, str) and src not in _VALID_AGENT_NAMES:
          unknown.add(src)
  ```
  It fails to flag findings where `source_agent` is missing, `None`, empty, or non-string, and it does not validate entries in `item.get("source_agents")` (the plural attribution list produced by Phase 7 `ResultAggregator` at `src/validation/aggregator.py#L143`).
- **Reproduction Scenario:** A malformed finding `{"finding": "Velocity spike"}` (missing `source_agent`) or `{"source_agent": "sherlock", "source_agents": ["sherlock", "rogue_agent"], "finding": "..."}` passes `_find_unknown_agents` undetected.
- **Remediation Guidance:** Require every non-empty finding to carry a valid `source_agent` string in `_VALID_AGENT_NAMES`, and validate every entry in `source_agents` when present.

### LOW-01 — `DecisionEvidence.metric_value` and `finding_summary` Never Populated
- **Severity:** Low
- **Location:** `src/agents/nexus/decision_engine.py#L85-L86`, `#L582-L606`
- **Details:** `DecisionEvidence` defines `finding_summary` and `metric_value: Decimal | None`, but `_extract_evidence` only populates `reference` and `source_agent`.

### LOW-02 — `failed_agents` Not Surfaced in `DecisionResult.limitations` When Omitted From `agg.limitations`
- **Severity:** Low
- **Location:** `src/agents/nexus/decision_engine.py#L213-L217`
- **Details:** When `agg.partial_success=True` and `agg.failed_agents` is non-empty, if `agg.limitations` does not mention the failed agent(s), `DecisionResult.limitations` does not record that partial failure occurred.

---

## 4. Test Coverage Gaps

In `tests/phase8/test_step2_decision_engine.py`:
1. No test passes `requested_action_hint` (e.g. `"create_fraud_case"` or `"escalate_account_review"`) alongside benign/informational findings (`MED-01`).
2. No test exercises negated phrases in findings or limitations (`"No fraud case warranted"`, `"No missing records"`, `MED-02`).
3. No test exercises missing/`None` `source_agent` or unknown `source_agents` entries in `findings` (`MED-03`).
4. No test exercises `validation_issues` with `severity="error"` (`src/agents/nexus/decision_engine.py#L365`).
5. No boundary tests for `Decimal` `risk_score` thresholds (`80`, `70`, `40`, `39.99`) or boolean/non-finite `risk_score` values.

---

## 5. Compatibility & Diff Findings

- **Phases 2–7 & Step 1 Compatibility:** Fully compatible. No existing Phase 1–7 or Step 1 files were modified; `src/agents/nexus/__init__.py` only adds re-exports for Step 2 symbols.
- **Git Diff Inspection:** `git status --short` shows only `M src/agents/nexus/__init__.py`, `?? src/agents/nexus/decision_engine.py`, `?? tests/phase8/test_step2_decision_engine.py`, and `?? docs/PHASE_8_STEP_2_IMPLEMENTATION_REPORT.md`. No `.env`, secrets, or database migrations were touched.

---

## 6. Verification Results

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 87 source files`
- **Pytest (`.venv\Scripts\pytest.exe -q`):** `196 passed, 1 warning in 4.08s` (0 failed, 0 skipped; 1 `LangChainPendingDeprecationWarning` from `langgraph.checkpoint.base`).
- **`git diff --check`:** Passed (exit code 0).

---

## 7. Final Recommendation

**NOT APPROVED** — Remediate `MED-01`, `MED-02`, and `MED-03`, add the missing regression tests, and re-verify before committing Step 2 or advancing to Step 3.
