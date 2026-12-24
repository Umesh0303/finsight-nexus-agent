# PHASE 8 — STEP 4 IMPLEMENTATION REPORT: RISK & POLICY EVALUATOR

**Baseline Commit:** `06082d99285f92486adfab67219add7dc2545b54` (`Phase 8 Step 3 complete - Deterministic Action Planner`)  
**Scope:** Phase 8 Step 4 only (Deterministic Risk & Policy Evaluator)

---

## 1. Implemented Components (`src/approvals/risk_policy_evaluator.py`)

### Evaluation Contracts (`BaseModel`, `frozen=True`)
- `PolicyEvaluationStatus(StrEnum)`: `policy_allowed`, `approval_required`, `policy_denied`, `invalid_proposal`.
- `PolicyReason`: `code`, `rule_name`, `message`.
- `PolicyEvaluationRequest`: `proposal` (`ActionProposal`), `identity` (`IdentityContext`), `evaluated_at` (tz-aware), optional `proposed_approver_id`, optional `proposed_approver_role`, optional `seen_idempotency_keys`.
- `PolicyEvaluationResult`: `evaluation_id`, `action_id`, `task_id`, `correlation_id`, `status`, `action_type`, `authoritative_risk_tier`, `policy_allowed`, `approval_required`, `eligible_approver_roles`, `approval_ttl`, `separation_of_duties_required`, `requester_user_id`, `requester_role`, `permitted_scope`, `payload_hash`, `policy_reasons`, `rejection_reasons`, `limitations`, `evaluated_at`, `is_mock`.
  - Model invariants enforce that `APPROVAL_REQUIRED` requires `policy_allowed=True`, `approval_required=True`, `approval_ttl`, `eligible_approver_roles`, `separation_of_duties_required=True`, and `is_mock=True` (and `APPROVAL_REQUIRED` is explicitly documented as a policy gate result, not an approval).

### `DeterministicRiskPolicyEvaluator`
1. **Hard Restricted-Action Lockout & Schema Re-validation:** Rejects Tier 3 restricted actions (`POLICY_DENIED`) and re-validates `ActionProposal` structure, `risk_tier`, `is_mock=True`, and canonical SHA-256 `payload_hash` (`INVALID_PROPOSAL`).
2. **Expiration, Server-Side TTL & Idempotency Conflict Checks:** Rejects expired proposals (`evaluated_at >= expires_at`), proposals exceeding `get_default_approval_ttl(action_type)`, and conflicting `idempotency_key` entries.
3. **Trusted Identity & Requester Consistency:** Enforces `account_status == "active"`, denies `customer` / `unassigned` / `DataScope.NONE`, and verifies `proposal.requester_user_id == identity.user_id`, `proposal.requester_role == identity.role`, and `ROLE_TO_SCOPE[identity.role] == identity.authorized_scope == proposal.permitted_scope`.
4. **Catalog & Phase 2 `ROLE_AGENT_SCOPE_MATRIX` Enforcement:** Cross-checks `ALLOWLISTED_ACTION_CATALOG` (`permitted_roles`, `permitted_scopes`, `source_agents`) and `ROLE_AGENT_SCOPE_MATRIX[identity.role][proposal.source_agent] == identity.authorized_scope`.
5. **Separation of Duties & Approver Eligibility:** Derives `eligible_approver_roles` from `catalog_entry.permitted_roles` (excluding `customer`/`unassigned`), prohibits self-approval (`proposed_approver_id == identity.user_id`), and rejects unauthorized `proposed_approver_role`s.
6. **`evaluate_with_permission_engine`:** Optionally invokes Phase 2 `PermissionEngine.authorize_agent(...)` to emit an immutable audit record.

---

## 2. Files Created and Modified

- **Created:**
  - `src/approvals/risk_policy_evaluator.py`
  - `tests/phase8/test_step4_risk_policy_evaluator.py`
  - `docs/PHASE_8_STEP_4_IMPLEMENTATION_REPORT.md`
- **Modified:**
  - `src/approvals/__init__.py` (re-exported Step 4 evaluator and schemas)

---

## 3. Verification Results

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 89 source files`
- **Pytest (`.venv\Scripts\pytest.exe -q`):** `242 passed, 1 warning in 4.49s` (0 failed, 0 skipped; 1 `LangChainPendingDeprecationWarning` from `langgraph.checkpoint.base`).
- **`git diff --check`:** Passed (exit code 0).

---

## 4. Safety & Scope Confirmations

- No HITL Approval Engine, approval APIs, approval persistence, action execution, or adapters were implemented.
- No database migrations, Supabase changes, commits, pushes, or deployments occurred.
