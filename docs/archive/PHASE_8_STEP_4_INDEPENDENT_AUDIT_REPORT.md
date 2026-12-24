# PHASE 8 — STEP 4: INDEPENDENT SECURITY & POLICY AUDIT REPORT

**Audit Target:** Phase 8 Step 4 — Deterministic Risk & Policy Evaluator  
**Baseline Commit:** `06082d99285f92486adfab67219add7dc2545b54` (`Phase 8 Step 3 complete - Deterministic Action Planner`)  
**Audit Mode:** Read-only independent review (no source or test files modified)  
**Final Audit Verdict:** **NOT APPROVED**

---

## 1. Scope and Methodology

Inspected actual source code, schemas, policies, and tests across:
- `src/approvals/risk_policy_evaluator.py` (lines 1–529)
- `src/approvals/__init__.py`
- `src/approvals/catalog.py`, `src/approvals/schemas.py`, `src/execution/schemas.py`
- `src/agents/nexus/action_planner.py`, `src/agents/nexus/decision_engine.py`
- `src/identity/models.py`, `src/permissions/controller.py`, `src/permissions/policies.py`
- `docs/PHASE_8_ACTION_TYPE_AND_RISK_MATRIX.md`, `docs/PHASE_8_APPROVAL_AND_AUTHORIZATION_MATRIX.md`
- `tests/phase8/test_step4_risk_policy_evaluator.py`, `docs/PHASE_8_STEP_4_IMPLEMENTATION_REPORT.md`

---

## 2. Security, Authorization & Approval Policy Findings

### MED-01 — `evaluate` Does Not Re-Validate `proposed_parameters` or `target_resource_id` Consistency
- **Severity:** **MEDIUM**
- **File & Function:** `src/approvals/risk_policy_evaluator.py` — `DeterministicRiskPolicyEvaluator.evaluate` (lines 179–260)
- **Exact Defect:** `ActionProposal.model_validate(raw_proposal)` only verifies that `proposed_parameters` is `dict[str, Any]` and matches `payload_hash`. `evaluate` does not re-validate `proposal.proposed_parameters` against the Step 3 strict action parameter schemas (`GenerateFinancialReportParams`, `GenerateBusinessReportParams`, `FlagTransactionForReviewParams`, `CreateFraudCaseParams`, `EscalateAccountReviewParams`) or check `target_resource_id == transaction_id / account_id`.
- **Reproduction Scenario:**
  1. Caller constructs an `ActionProposal` directly with `action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW`, `target_resource_id="txn-1"`, `proposed_parameters={"unexpected": "payload"}`, and a matching `compute_canonical_payload_hash(...)`.
  2. `evaluator.evaluate(...)` returns `PolicyEvaluationStatus.APPROVAL_REQUIRED` (`policy_allowed=True`) instead of `INVALID_PROPOSAL`.
- **Security / Business Impact:** Allows malformed or arbitrary parameter payloads (or mismatched `transaction_id`/`account_id`) to pass the Risk & Policy Evaluator if not created through `DeterministicActionPlanner`.
- **Recommended Remediation:** Validate `proposal.proposed_parameters` against the strict `extra="forbid"` parameter schema for `proposal.action_type` and enforce `target_resource_id` consistency (`transaction_id` / `account_id`), failing closed with `INVALID_PROPOSAL` on violation.

### MED-02 — Cross-Scope Approver Allowed for `generate_financial_report`
- **Severity:** **MEDIUM**
- **File & Function:** `src/approvals/risk_policy_evaluator.py` — `DeterministicRiskPolicyEvaluator.evaluate` (lines 380–418)
- **Exact Defect:** `eligible_approver_roles` is computed solely from `catalog_entry.permitted_roles` without filtering by `proposal.permitted_scope`:
  ```python
  eligible_approver_roles = frozenset(
      r
      for r in catalog_entry.permitted_roles
      if r not in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}
  )
  ```
  For `ActionType.GENERATE_FINANCIAL_REPORT`, `permitted_roles` contains `{ADMIN, RISK_ANALYST, BUSINESS_ANALYST}`. When a `risk_analyst` proposes `generate_financial_report` with `permitted_scope=DataScope.RISK_SCOPE`, `eligible_approver_roles` includes `BUSINESS_ANALYST`, and `proposed_approver_role=DashboardRole.BUSINESS_ANALYST` is accepted. Likewise, `RISK_ANALYST` is accepted for `BUSINESS_SCOPE`, and both are listed for `ADMIN_SCOPE`.
- **Reproduction Scenario:**
  1. `risk_analyst` submits a valid `GENERATE_FINANCIAL_REPORT` proposal (`permitted_scope=RISK_SCOPE`).
  2. `evaluate(PolicyEvaluationRequest(proposal=prop, identity=risk_ident, proposed_approver_id=uuid4(), proposed_approver_role=DashboardRole.BUSINESS_ANALYST))` returns `APPROVAL_REQUIRED` instead of `POLICY_DENIED`.
- **Security / Business Impact:** Violates `docs/PHASE_8_APPROVAL_AND_AUTHORIZATION_MATRIX.md` Section 3 Rule 2 ("Scope Isolation: A `business_analyst` can never approve or execute a `risk_scope` action, and a `risk_analyst` can never approve or execute a `business_scope`-only action").
- **Recommended Remediation:** Filter `eligible_approver_roles` by scope compatibility: `ADMIN` is eligible across scopes, while `RISK_ANALYST` is eligible only when `proposal.permitted_scope == DataScope.RISK_SCOPE` and `BUSINESS_ANALYST` only when `proposal.permitted_scope == DataScope.BUSINESS_SCOPE`.

### LOW-01 — `evaluate_with_permission_engine` Does Not Wrap `AuthorizationError`
- **Severity:** **LOW**
- **File & Function:** `src/approvals/risk_policy_evaluator.py` — `DeterministicRiskPolicyEvaluator.evaluate_with_permission_engine` (lines 464–479)
- **Exact Defect:** If a custom `PermissionEngine` raises `AuthorizationError` after `evaluate()` returned `policy_allowed=True`, `evaluate_with_permission_engine` propagates the exception rather than converting it into a structured `PolicyEvaluationResult(status=POLICY_DENIED)`.
- **Recommended Remediation:** Catch `AuthorizationError` in `evaluate_with_permission_engine` and return `self._deny_or_invalid(..., status=PolicyEvaluationStatus.POLICY_DENIED, code="permission_engine_denied", ...)`.

---

## 3. Architecture Compliance

- **1 + 3 Topology & Boundaries:** Preserved. NEXUS remains the sole orchestrator; Step 4 implements only policy evaluation (no approval engine, no approval persistence/APIs, no execution adapters, no DB migrations, no Supabase calls).
- **Phase 1–7 & Step 1–3 Contracts:** Intact; no unrelated files modified.
- **Tier 3 Hard Lockout & TTLs:** All 9 Tier 3 restricted categories fail closed (`POLICY_DENIED`), and TTLs match `24h` (Tier 1), `12h` (`flag_transaction_for_review`, `create_fraud_case`), and `4h` (`escalate_account_review`).
- **`APPROVAL_REQUIRED` Isolation:** `evaluate()` never returns `POLICY_ALLOWED` for Tier 1/Tier 2 actions and never records an approval.

---

## 4. Test Coverage Gaps

In `tests/phase8/test_step4_risk_policy_evaluator.py`:
1. **Cross-scope approver rejection (`MED-02`):** No test checks `business_analyst` attempting to approve a `risk_scope` `generate_financial_report` (or `risk_analyst` approving `business_scope` / `admin_scope`).
2. **Arbitrary `proposed_parameters` with valid hash (`MED-01`):** No test constructs an `ActionProposal` with unexpected/missing action parameters and matching hash.
3. **TTL extension tampering:** No test checks `proposal.expires_at > proposal.created_at + default_ttl` (`excessive_proposal_ttl`).
4. **Exact expiration boundary:** No test checks `evaluated_at == proposal.expires_at` (reject) vs `evaluated_at < proposal.expires_at` (allow).
5. **`PermissionEngine` denial path:** No test verifies `evaluate_with_permission_engine` behavior when `PermissionEngine` denies an invocation.

---

## 5. Verification Results

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 89 source files`
- **Pytest (`.venv\Scripts\pytest.exe -q`):** `242 passed, 1 warning in 4.20s` (0 failed, 0 skipped; 1 `LangChainPendingDeprecationWarning` from `langgraph.checkpoint.base`).
- **`git diff --check`:** Passed (exit code 0).
- **Git Status:** Only `M src/approvals/__init__.py`, `?? src/approvals/risk_policy_evaluator.py`, `?? tests/phase8/test_step4_risk_policy_evaluator.py`, and `?? docs/PHASE_8_STEP_4_IMPLEMENTATION_REPORT.md`.

---

## 6. Known Limitations

- Resource ownership (confirming a `risk_analyst` or `business_analyst` is authorized for a specific `customer_id` / `account_id`) cannot be verified from identifier syntax alone and must be revalidated at execution time via `PermissionEngine` / `ApprovedToolGateway`.

---

## 7. Final Audit Verdict

**NOT APPROVED** — Remediate `MED-01` (strict parameter & target resource validation in evaluator), `MED-02` (scope-isolated `eligible_approver_roles` for `generate_financial_report`), and `LOW-01`, add the missing adversarial tests, and re-verify before committing Step 4.
