# PHASE 8 (STEPS 5–8) — COMPREHENSIVE INDEPENDENT SECURITY AUDIT REPORT

**Audit Target:** Phase 8 Steps 5–8 (HITL Approval Engine, Controlled Execution Engine, Verification Engine, NEXUS & API v1 Integration)  
**Baseline Commit:** `3c0704acfc77de6ce9b93627a1c7275d1aadfb95` (`Phase 8 Step 4 complete - Risk and Policy Evaluator`)  
**Audit Mode:** Read-only independent review (no source or test files modified)  
**Final Verdict:** **NOT APPROVED**

---

## 1. Executive Summary

An independent security, architecture, integration, and reliability audit was conducted across Phase 8 Steps 5–8. The core separation between approval and execution, `MockActionAdapter` mock-only enforcement, per-action concurrency locking, and `1 + 3` agent topology (`NEXUS` + `FINN`, `SHERLOCK`, `ATLAS`) are well structured.

However, inspection of actual source code identified **two High-severity** findings (`HIGH-01`, `HIGH-02`), **two Medium-severity** findings (`MED-01`, `MED-02`), and **one Low-severity** finding (`LOW-01`) across orchestrator policy enforcement, pre-execution requester revalidation, verification persistence, and denial audit logging. Remediation is required before final Phase 8 approval and commit.

---

## 2. Files and Components Audited

- **Step 5:** `src/approvals/repository.py`, `src/approvals/engine.py`, `src/approvals/__init__.py`, `src/audit/models.py`, `tests/phase8/test_step5_approval_engine.py`, `docs/PHASE_8_STEP_5_IMPLEMENTATION_REPORT.md`
- **Step 6:** `src/execution/adapters.py`, `src/execution/repository.py`, `src/execution/engine.py`, `src/execution/__init__.py`, `tests/phase8/test_step6_execution_engine.py`, `docs/PHASE_8_STEP_6_IMPLEMENTATION_REPORT.md`
- **Step 7:** `src/execution/verifier.py`, `tests/phase8/test_step7_verification_engine.py`, `docs/PHASE_8_STEP_7_IMPLEMENTATION_REPORT.md`
- **Step 8:** `src/agents/nexus/orchestrator.py`, `src/api/v1/actions.py`, `src/api/dependencies.py`, `src/api/v1/router.py`, `tests/phase8/test_step8_nexus_integration.py`, `docs/PHASE_8_STEP_8_IMPLEMENTATION_REPORT.md`, `docs/PHASE_8_COMPLETE_IMPLEMENTATION_REPORT.md`
- **Phases 2–7 & Steps 1–4 Compatibility:** `src/identity/models.py`, `src/permissions/controller.py`, `src/approvals/catalog.py`, `src/approvals/risk_policy_evaluator.py`, `src/agents/nexus/decision_engine.py`, `src/agents/nexus/action_planner.py`

---

## 3. Security Findings (Steps 5–8)

### HIGH-01 — `NexusOrchestrator.evaluate_and_plan_action` Skips Policy Evaluation When `approval_engine is None`
- **Severity:** **HIGH** (Step 8)
- **File & Function:** `src/agents/nexus/orchestrator.py` — `NexusOrchestrator.evaluate_and_plan_action` (lines 173–181)
- **Exact Defect:**
  ```python
  if approval_engine is None:
      policy_eval = DeterministicRiskPolicyEvaluator().evaluate_with_permission_engine
      _ = policy_eval
      return NexusActionPipelineResult(
          task_status=TaskStatus.AWAITING_APPROVAL,
          decision_result=decision,
          action_proposal=proposal,
          approval_request=None,
      )
  ```
  `policy_eval` is assigned as a bound method reference and discarded (`_ = policy_eval`) without ever being invoked.
- **Reproduction Scenario:** Call `await orchestrator.evaluate_and_plan_action(..., approval_engine=None)`. `DeterministicRiskPolicyEvaluator` and `PermissionEngine` never execute, yet `TaskStatus.AWAITING_APPROVAL` and `action_proposal` are returned.
- **Impact:** Bypasses Step 4 `DeterministicRiskPolicyEvaluator` and `PermissionEngine` auditing whenever `approval_engine` is omitted.
- **Recommended Remediation:** Invoke `await DeterministicRiskPolicyEvaluator(permission_engine=...).evaluate_with_permission_engine(...)` and return `TaskStatus.REJECTED` / `FAILED` if `not policy_result.policy_allowed`.

### HIGH-02 — `ControlledActionExecutionEngine` Synthesizes `"active"` Requester Identity When `requester_identity is None`
- **Severity:** **HIGH** (Step 6 / Step 8)
- **File & Function:** `src/execution/engine.py` — `ControlledActionExecutionEngine.execute_approved_action` (lines 213–219) and `src/api/v1/actions.py` — `execute_action` (lines 169–171)
- **Exact Defect:** When `requester_identity` is `None` (which is always the case from `POST /api/v1/agent/actions/{action_id}/execute`), `execute_approved_action` fabricates:
  ```python
  effective_requester = requester_identity or IdentityContext(
      user_id=proposal.requester_user_id,
      role=proposal.requester_role,
      account_status="active",
      ...
  )
  ```
- **Reproduction Scenario:**
  1. `risk_analyst` proposes an action; `admin` approves it.
  2. `risk_analyst`'s account is subsequently suspended or demoted (`public.profiles.account_status = "suspended"`).
  3. `admin` calls `POST /api/v1/agent/actions/{action_id}/execute`. Because `effective_requester` hardcodes `account_status="active"` from the stale `proposal.requester_role`, execution succeeds instead of failing closed.
- **Impact:** Violates the requirement that requester identity and current permissions be revalidated immediately before execution.
- **Recommended Remediation:** Accept an optional trusted requester profile resolver / `IdentityService` / `ProfileStore` (or require explicit server-side requester re-resolution when `executor_identity.user_id != proposal.requester_user_id` if a profile store is configured, and when `executor_identity.user_id == proposal.requester_user_id` use `executor_identity` directly rather than synthesizing a fresh `"active"` `IdentityContext`).

### MED-01 — `VerificationRepository` Never Populated During Execution
- **Severity:** **MEDIUM** (Step 6 / Step 7)
- **File & Function:** `src/execution/engine.py` — `ControlledActionExecutionEngine.execute_approved_action` (lines 372–377) and `src/api/dependencies.py` (lines 129–133)
- **Exact Defect:** `ControlledActionExecutionEngine` invokes `self._verifier.verify(...)` instead of `await self._verifier.verify_and_record(...)`, even though `DeterministicVerificationEngine` is initialized with `InMemoryVerificationRepository` and `AuditService`.
- **Reproduction Scenario:** Execute an approved action via `POST /api/v1/agent/actions/{action_id}/execute`, then inspect `verification_repo.get_by_execution_id(outcome.execution_id)` -> returns `None`, and `AuditEventType.ACTION_VERIFIED` is never recorded.
- **Impact:** Verification evidence is not persisted to `VerificationRepository`, and verification audit events are missing.
- **Recommended Remediation:** Support async `verify_and_record(...)` on `PostExecutionVerifier` (or invoke it in `ControlledActionExecutionEngine`) so `VerificationRecord` and `ACTION_VERIFIED` / `ACTION_VERIFICATION_REQUIRED` are recorded atomically.

### MED-02 — Denied Approval and Execution Attempts Not Audited
- **Severity:** **MEDIUM** (Step 5 / Step 6)
- **File & Function:** `src/approvals/engine.py` (`submit_decision`, lines 184–295) and `src/execution/engine.py` (`execute_approved_action`, lines 101–253)
- **Exact Defect:** While `ACTION_EXPIRED` and `ACTION_POLICY_DENIED` emit `AuditEvent`s, security-relevant denials in `submit_decision` (`self_approval_prohibited`, `unauthorized_approver_role`, `payload_hash_mismatch`, `approval_already_decided`) and `execute_approved_action` (`approval_required`, `approval_expired`, `payload_hash_mismatch`, `executor_scope_mismatch`, `permission_engine_denied`) raise errors without calling `self._audit.record(...)`.
- **Impact:** Security monitoring lacks immutable audit records for blocked self-approvals, tampering attempts, and unauthorized execution attempts.
- **Recommended Remediation:** Emit `DENY` `AuditEvent`s before raising `ApprovalEngineError` / `ExecutionEngineError` on security rejections.

### LOW-01 — Unbounded `_action_locks` Dictionaries
- **Severity:** **LOW** (Step 5 / Step 6)
- **File & Function:** `src/approvals/engine.py#L55`, `src/execution/engine.py#L80`
- **Exact Defect:** `_action_locks: dict[UUID, asyncio.Lock]` grows indefinitely without cleanup after terminal transitions.

---

## 4. API Endpoint Security Matrix (`src/api/v1/actions.py`)

| Endpoint | Auth | Role / Scope Check | Ownership / SoD | Replay / Idempotency |
|---|---|---|---|---|
| `GET /api/v1/agent/tasks/{task_id}/actions` | `get_identity_context` | Denies `customer`/`unassigned` (403); filters by `ADMIN` / requester / `authorized_scope` | Scoped read | Read-only |
| `GET /api/v1/agent/actions/{action_id}` | `get_identity_context` | `get_approval` denies `customer`/`unassigned`/cross-scope (403) | Scoped read | Read-only |
| `POST /api/v1/agent/actions/{action_id}/approve` | `get_identity_context` | `submit_decision` enforces eligible role + scope (403) | `approver != requester` (403); binds `payload_hash` (409) | Replay returns `409` (`approval_already_decided`) |
| `POST /api/v1/agent/actions/{action_id}/reject` | `get_identity_context` | `submit_decision` enforces eligible role + scope (403) | `approver != requester` (403); requires `rejection_reason` | Terminal `409` on replay |
| `POST /api/v1/agent/actions/{action_id}/cancel` | `get_identity_context` | `ADMIN` or `requester_user_id` only (403) | Requester / Admin | Terminal `409` on replay |
| `POST /api/v1/agent/actions/{action_id}/execute` | `get_identity_context` | `executor_scope_mismatch` (403), `PermissionEngine` (403) | **Gap (`HIGH-02`)**: synthesizes `requester_identity` when `None` | Idempotent per `action_id` / `idempotency_key` |

---

## 5. Adversarial & Storage Assessment

- **Covered Safely:** Self-approval, cross-scope approval, customer/unassigned role escalation, approval replay (`409`), expiry (`410`), payload hash tampering (`409`), Tier 3 action injection, execute-before-approval (`409`), execute-after-rejection (`409`), execute-after-expiration (`410`), concurrent duplicate execution, mock-only provenance (`is_mock=True`), and `MockActionAdapter` isolation.
- **Storage & Deployment Limitations:** `InMemoryApprovalRepository`, `InMemoryExecutionRepository`, `InMemoryVerificationRepository`, and `InMemoryAuditRepository` are development/test-only stores with no restart durability or cross-worker locking; PostgreSQL `agent_system` persistence and production adapters are required before production deployment.

---

## 6. Verification Results

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!` (`RUFF_EXIT=0`)
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 96 source files` (`MYPY_EXIT=0`)
- **Pytest (`.venv\Scripts\pytest.exe -q`):** `259 passed, 1 warning in 4.44s` (`PYTEST_EXIT=0`, 0 failed, 0 skipped; 1 `LangChainPendingDeprecationWarning` from `langgraph.checkpoint.base`)
- **`git diff --check`:** Passed (`DIFF_CHECK_EXIT=0`)

---

## 7. Final Verdict

**NOT APPROVED** — Remediate `HIGH-01`, `HIGH-02`, `MED-01`, and `MED-02`, add adversarial regression tests for each, and re-audit before committing Phase 8 Steps 5–8.
