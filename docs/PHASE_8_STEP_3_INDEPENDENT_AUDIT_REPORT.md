# PHASE 8 — STEP 3: INDEPENDENT SECURITY & CORRECTNESS AUDIT REPORT

**Audit Target:** Phase 8 Step 3 — Deterministic Action Planner  
**Baseline Commits:** `816cec01c13ee9d841e70d449f5c32217cab7d1d`, `6fc420af99e7bb09bba65948fefe5c57b98033ef`  
**Audit Mode:** Read-only independent review (no source or test files modified)  
**Final Audit Verdict:** **NOT APPROVED**

---

## 1. Audit Scope and Methodology

Inspected actual source code, schemas, tests, and Git diff across:
- `src/agents/nexus/action_planner.py` (lines 1–370)
- `src/agents/nexus/__init__.py` (lines 1–55)
- `src/agents/nexus/decision_engine.py` (Step 2)
- `src/approvals/catalog.py`, `src/approvals/schemas.py`, `src/execution/schemas.py` (Step 1)
- `src/identity/models.py`, `src/permissions/controller.py` (Phase 2)
- `tests/phase8/test_step3_action_planner.py`, `docs/PHASE_8_STEP_3_IMPLEMENTATION_REPORT.md`

Verified all 18 security checks, architectural boundaries, and adversarial test gaps.

---

## 2. Architecture Compliance

- **1 + 3 Agent Topology:** Preserved (`NEXUS` + `FINN`, `SHERLOCK`, `ATLAS`); no new agents or orchestrators introduced.
- **Boundary Discipline:** `DeterministicActionPlanner` neither approves nor executes actions; no Risk & Policy Evaluator, approval persistence, execution adapter, DB migration, Supabase call, or Gemini call was introduced.
- **Catalog & Step 1 Contracts:** Strictly reuses `ALLOWLISTED_ACTION_CATALOG`, `ActionProposal`, `compute_canonical_payload_hash`, `get_default_approval_ttl`, `IdentityContext`, and `ROLE_TO_SCOPE`.

---

## 3. Security, Logic & Data-Integrity Findings

### HIGH-01 — Cross-User Idempotency Key Collision & Cross-User Deduplication Bypass
- **Severity:** **HIGH**
- **Affected File & Function:** `src/agents/nexus/action_planner.py` — `DeterministicActionPlanner.plan` (line 324) and `DeterministicActionPlanner.deduplicate_proposals` (lines 359–369)
- **Exact Defect / Risk:**
  1. `idempotency_key` is generated without `identity.user_id`:
     ```python
     idempotency_key = f"p8:{decision.task_id}:{action_type.value}:{payload_hash[:24]}"
     ```
  2. `deduplicate_proposals` deduplicates solely on `proposal.idempotency_key` without checking `proposal.requester_user_id` or `proposal.payload_hash`:
     ```python
     if proposal.idempotency_key in seen_keys:
         continue
     ```
- **Reproduction Scenario:**
  1. User A and User B both plan an `ActionProposal` referencing the same `task_id`, `action_type`, `target_resource_id`, and `proposed_parameters` (for example, when an admin/analyst re-plans or two callers share a task context).
  2. Both proposals receive the exact same `idempotency_key` (and `action_id`).
  3. Calling `planner.deduplicate_proposals([proposal_user_a, proposal_user_b])` silently drops User B's proposal and retains only User A's proposal, violating cross-user isolation.
- **Security / Business Impact:** Cross-user idempotency key collision and potential cross-user proposal attribution leak when proposals are batched or deduplicated.
- **Recommended Remediation:**
  1. Scope `idempotency_key` (and `uuid5` `action_id` seed) to `identity.user_id` (e.g. include `identity.user_id` in the seed and key format, keeping total length `<= 128`).
  2. Key `deduplicate_proposals` on `(proposal.requester_user_id, proposal.idempotency_key, proposal.payload_hash)` so proposals from distinct users or distinct full hashes are never collapsed together.

### MED-01 — Target Resource ID Substitution Between Proposal Header and Action Parameters
- **Severity:** **MEDIUM**
- **Affected File & Function:** `src/agents/nexus/action_planner.py` — `DeterministicActionPlanner.plan` (lines 300–318)
- **Exact Defect / Risk:** For `FLAG_TRANSACTION_FOR_REVIEW` (`transaction_id` in `FlagTransactionForReviewParams`) and `ESCALATE_ACCOUNT_REVIEW` (`account_id` in `EscalateAccountReviewParams`), `request.target_resource_id` is validated independently of `proposed_parameters` without enforcing equality.
- **Reproduction Scenario:**
  Caller submits `ActionPlanRequest(..., target_resource_id="txn-approved-001", proposed_parameters={"transaction_id": "txn-other-999", "reason_code": "velocity_spike", "severity": "high"})`. `plan()` succeeds and produces an `ActionProposal` whose header targets `txn-approved-001` while its execution parameters target `txn-other-999`.
- **Security / Business Impact:** Resource ID substitution could cause a human approver reviewing `target_resource_id` to approve an action whose parameters act on a different transaction or account.
- **Recommended Remediation:** Enforce `validated_params.transaction_id == request.target_resource_id` for `FLAG_TRANSACTION_FOR_REVIEW` and `validated_params.account_id == request.target_resource_id` for `ESCALATE_ACCOUNT_REVIEW`, raising `ActionPlanningError(..., reason_code="target_resource_mismatch")` on mismatch.

### LOW-01 — Short `DecisionReason` Message Can Trigger Unwrapped `ValidationError`
- **Severity:** **LOW**
- **Affected File & Function:** `src/agents/nexus/action_planner.py` — `DeterministicActionPlanner.plan` (line 330, line 340)
- **Exact Defect / Risk:** `DecisionReason.message` permits `min_length=3`, whereas `ActionProposal.business_justification` requires `min_length=5`. A valid `DecisionResult` with a single 3–4 character reason message (`"ok."`) causes `ActionProposal(...)` to raise an unwrapped Pydantic `ValidationError` rather than `ActionPlanningError`. Also, `justification[:2000]` truncates long justifications without indication.
- **Recommended Remediation:** Validate minimum justification length before constructing `ActionProposal` (raising `ActionPlanningError` if `< 5` chars) and avoid silent truncation where possible.

### INFO-01 — No Cross-Check of `target_resource_id` Against `evidence_references`
- **Severity:** **INFORMATIONAL**
- **Affected File & Function:** `src/agents/nexus/action_planner.py` — `DeterministicActionPlanner.plan`
- **Details:** `plan()` verifies `target_resource_id` syntax (`^[A-Za-z0-9:_\-.]{1,128}$`), while scope-level resource authorization is intentionally deferred to Step 4 (`Risk & Policy Evaluator` + `PermissionEngine`).

---

## 4. Test Coverage Gaps

In `tests/phase8/test_step3_action_planner.py`:
1. **Cross-user deduplication & idempotency isolation:** Missing test verifying two users planning the same `task_id` / payload receive distinct `idempotency_key`s and are not collapsed by `deduplicate_proposals` (`HIGH-01`).
2. **Resource ID substitution:** Missing test for `target_resource_id != proposed_parameters["transaction_id"]` and `target_resource_id != proposed_parameters["account_id"]` (`MED-01`).
3. **Restricted action injection via tampered `DecisionResult`:** Missing test using `DecisionResult.model_construct(..., selected_action_type="account_freeze_unfreeze")` to verify fail-closed rejection.
4. **Inactive account & naive `planned_at`:** Missing tests for `account_status != "active"` in `ActionPlanRequest` and naive `planned_at`.
5. **Different payloads on same `task_id`:** Missing test confirming distinct `proposed_parameters` produce distinct `payload_hash` and `idempotency_key`.

---

## 5. Verification Results

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 88 source files`
- **Pytest (`.venv\Scripts\pytest.exe -q`):** `222 passed, 1 warning in 4.03s` (0 failed, 0 skipped; 1 `LangChainPendingDeprecationWarning` from `langgraph.checkpoint.base`).
- **`git diff --check`:** Passed (exit code 0).
- **Git Status:** Only `M src/agents/nexus/__init__.py`, `?? src/agents/nexus/action_planner.py`, `?? tests/phase8/test_step3_action_planner.py`, and `?? docs/PHASE_8_STEP_3_IMPLEMENTATION_REPORT.md`.

---

## 6. Known Limitations

- Step 3 does not perform server-side customer-to-analyst ownership checks on `target_resource_id` (deferred to Step 4 Risk & Policy Evaluator and `PermissionEngine`).

---

## 7. Final Audit Verdict

**NOT APPROVED** — Remediate `HIGH-01` (user-scoped `idempotency_key` and cross-user safe `deduplicate_proposals`) and `MED-01` (resource ID consistency between `target_resource_id` and action parameters), add the missing adversarial tests, and re-verify before Step 4.
