# PHASE 8 — STEP 2 IMPLEMENTATION REPORT: DETERMINISTIC DECISION ENGINE

**Baseline Commits:**
- `ee84ee78552c41fbcfa3c6bee389434ea23f50c1` (`Phase 8 Step 1 complete - Core Schemas and Action Catalog`)
- `364fb6ec8ac598c11aa8fbf0be03106e7c1f880a` (`Docs: add Phase 8 Step 1 final commit report`)

**Scope:** Phase 8 Step 2 only (Deterministic Decision Engine & Decision Schemas)

---

## 1. Implemented Components (`src/agents/nexus/decision_engine.py`)

### Decision Schemas (Pydantic v2, `frozen=True`)
- `DecisionStatus(StrEnum)`: `action_justified`, `no_action_required`, `insufficient_evidence`, `conflicting_evidence`, `action_not_permitted`.
- `DecisionReason`: `code`, `rule_name`, `message` (non-blank validated).
- `DecisionEvidence`: `reference`, `source_agent` (`AgentName`), `finding_summary`, `metric_value` (`Decimal | None`).
- `RejectedAlternative`: `candidate_action`, `reason_code`, `explanation`.
- `ConfidenceAssessment`: `overall_confidence`, `threshold_applied`, `meets_threshold`, `evidence_count`, `finding_count`, `conflict_count`.
- `DecisionRequest`: `task_id`, `correlation_id`, `identity` (`IdentityContext`), `aggregated_result` (`AggregatedTaskResult`), `requested_action_hint`, `min_confidence_threshold` (default `0.65`), `evaluated_at` (tz-aware).
- `DecisionResult`: `decision_id`, `task_id`, `correlation_id`, `status`, `selected_action_type`, `supporting_findings`, `evidence_references`, `confidence_assessment`, `rejected_alternatives`, `reasons`, `limitations`, `evaluated_at`, `source_agents`, `is_mock`.
  - Model invariants enforce that `selected_action_type` is required and non-`None` iff `status == DecisionStatus.ACTION_JUSTIFIED`, and `ACTION_JUSTIFIED` requires non-empty `evidence_references` and `confidence_assessment.meets_threshold is True`.

### `DeterministicDecisionEngine.evaluate(request: DecisionRequest) -> DecisionResult`
1. **Identity & Role Gate (Fail-Closed):** Rejects inactive accounts, `customer`, `unassigned`, and `DataScope.NONE` with `ACTION_NOT_PERMITTED`.
2. **Restricted / Unsupported Action Hint Gate:** Rejects all 9 `RestrictedActionCategory` values and any non-allowlisted action with `ACTION_NOT_PERMITTED` and a `RejectedAlternative` entry.
3. **Structural & Provenance Validation:** Rejects `task_id` mismatches, unrecognized source agents in `data_sources` / `findings` / `evidence_references`, and `severity == "error"` validation issues (`INSUFFICIENT_EVIDENCE`).
4. **Conflict & Limitation Gate:** Blocks on `conflicts` / `unresolved_conflicts` or contradictory limitations (`CONFLICTING_EVIDENCE`) and missing/insufficient-data limitations (`INSUFFICIENT_EVIDENCE`).
5. **Evidence, Findings & Confidence Gate:** Deduplicates findings and evidence; fails closed with `INSUFFICIENT_EVIDENCE` if `successful_agents`, `findings`, or `evidence_references` are empty, or if `overall_confidence < min_confidence_threshold`.
6. **Deterministic Candidate Selection & Catalog Gate:**
   - Uses `Decimal` for numeric/risk-score threshold evaluation (`risk_score >= Decimal("80")` -> `escalate_account_review`; `>= Decimal("70")` -> `create_fraud_case`; `>= Decimal("40")` -> `flag_transaction_for_review`), and maps `ATLAS`/`FINN` report-worthy findings to `generate_business_report` / `generate_financial_report`.
   - Returns `NO_ACTION_REQUIRED` for purely informational findings.
   - Verifies every candidate against `ALLOWLISTED_ACTION_CATALOG` (`permitted_roles`, `ROLE_TO_SCOPE` / `permitted_scopes`, and `source_agents`), recording non-selected or unauthorized candidates in `rejected_alternatives`.
   - Preserves `is_mock` provenance and appends an explicit synthetic-data limitation when `contains_mock_data=True`.

---

## 2. Files Created and Modified

- **Created:**
  - `src/agents/nexus/decision_engine.py`
  - `tests/phase8/test_step2_decision_engine.py`
  - `docs/PHASE_8_STEP_2_IMPLEMENTATION_REPORT.md`
- **Modified:**
  - `src/agents/nexus/__init__.py` (re-exported Step 2 public symbols)

---

## 3. Verification Results (Post-Remediation)

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 87 source files`
- **Pytest (`.venv\Scripts\pytest.exe -q`):** `209 passed, 1 warning in 4.13s` (0 failed, 0 skipped; 1 `LangChainPendingDeprecationWarning` from `langgraph.checkpoint.base`).
- **`git diff --check`:** Passed (exit code 0).

---

## 4. Step 2 Remediation Summary

1. **MED-01 — Untrusted `requested_action_hint` Guard:**
   - Removed the `_select_candidate_actions` bypass. Action eligibility is now derived exclusively from validated aggregated findings, metrics, evidence, and catalog rules.
   - Unsupported hints are ignored, recorded in `rejected_alternatives` (`hint_not_supported_by_evidence`), and documented in `reasons` (`hint_ignored_unsupported_by_evidence`).
2. **MED-02 — Negation, Ambiguity & Structured Matching:**
   - Replaced naive substring checks with negation-aware regexes (`_NEGATED_ACTION_RE`, `_NEGATED_LIMITATION_RE`) and word-boundary matching, plus structured `recommended_action` and `Decimal` `risk_score` evaluation.
   - Negated phrases (`"No fraud case warranted"`, `"Fraud case is not required"`, `"No missing transactions"`) no longer trigger false-positive actions or blocks.
   - Ambiguous findings (`"Inconclusive"`, `"cannot determine"`, etc.) without structured triggers fail closed with `INSUFFICIENT_EVIDENCE`.
3. **MED-03 — Complete Source-Agent Provenance Validation:**
   - `_find_unknown_agents` and `_extract_evidence` now reject missing, `None`, blank, non-string, and unknown `source_agent` values, as well as invalid or unknown entries in finding-level `source_agents` lists.
4. **LOW-01 — `DecisionEvidence` Enrichment:**
   - `_extract_evidence` populates `finding_summary` and `metric_value` (`Decimal`) from validated findings and `SHERLOCK` `risk_score` metrics when available.
5. **LOW-02 — Failed Agent Limitations:**
   - Partial-success `failed_agents` are explicitly surfaced in `DecisionResult.limitations` even when omitted from `agg.limitations`.

---

## 5. Assumptions, Thresholds & Limitations

- Default `min_confidence_threshold` is `0.65` (configurable per `DecisionRequest`).
- Risk-score action thresholds (`80`, `70`, `40`) are evaluated deterministically using `Decimal`.
- Step 2 implements decision evaluation only; `ActionPlanner` (Step 3), `Risk & Policy Evaluator`, `HITL Approval Engine`, `Controlled Execution Engine`, and `Verification Engine` are deferred to subsequent Phase 8 steps.
- No database migrations, Supabase changes, LLM authorization calls, commits, pushes, or deployments occurred.
