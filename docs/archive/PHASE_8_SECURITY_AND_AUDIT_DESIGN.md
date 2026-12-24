# PHASE 8 — SECURITY AND AUDIT DESIGN

**Status:** Design & Planning Only  
**Foundation:** Builds directly on Phase 2 (`src/identity/`, `src/permissions/`, `src/tools/gateway.py`) and `src/audit/` (`AuditEvent`, `sanitize_audit_metadata`).

---

## 1. Threat Model & Mandatory Controls

| Threat / Risk | Phase 8 Control |
|---|---|
| **Approval Payload Tampering** | `ActionProposal.payload` is canonicalized (sorted keys, UTF-8, compact JSON) and hashed with SHA-256 (`payload_hash`). Approval binds to `approved_payload_hash`. Execution recomputes the hash and aborts on mismatch. |
| **Stale / Expired Approval Execution** | Every proposal has an explicit `expires_at_utc`. Both approval and execution fail closed if `now_utc >= expires_at_utc`. |
| **Privilege Escalation / Self-Approval** | `PolicyEvaluator` enforces `approver_user_id != requester_user_id` for all Tier 2 actions, checks `approver_role` against `APPROVAL_AUTHORIZATION_MATRIX`, and re-checks `IdentityContext` + `PermissionEngine` immediately before execution. |
| **Role/Permission Drift Between Approval & Execution** | Even if a user was authorized when approving, `ExecutionEngine` revalidates the caller's current `IdentityContext` (`account_status == active`) and `PermissionEngine` at execution time. Suspended/demoted users fail closed. |
| **Duplicate / Replay Execution** | Each proposal has a deterministic `idempotency_key`. `ExecutionEngine` maintains an `asyncio.Lock` per `action_id` and tracks completed `idempotency_key`s so repeated `execute` calls return the existing outcome without re-running the adapter. |
| **LLM Prompt Injection Triggering Actions** | `DecisionEngine` uses deterministic Python rules only; Gemini never selects `action_type`, `target_resource_id`, `permitted_scope`, or `risk_level`. Any unallowlisted or restricted action is blocked regardless of prompt/LLM output. |
| **Synthetic Data Triggering Real Actions** | If `AggregatedTaskResult.contains_mock_data` is `True`, `ActionProposal.is_mock=True` is propagated and production adapters reject `is_mock=True` proposals (only `MockActionAdapter` may execute them in test/dev mode). |
| **Bypassing ApprovedToolGateway / Direct SQL** | `ActionAdapter` implementations execute strictly through allowlisted adapter methods and `ApprovedToolGateway`—never raw SQL or Supabase service-role bypasses. |

---

## 2. Cryptographic Payload Binding

1. **Canonical Serialization:**
   ```python
   canonical = json.dumps(
       {
           "action_type": proposal.action_type.value,
           "target_resource_type": proposal.target_resource_type,
           "target_resource_id": proposal.target_resource_id,
           "permitted_scope": proposal.permitted_scope.value,
           "payload": proposal.payload,
       },
       sort_keys=True,
       separators=(",", ":"),
       ensure_ascii=True,
   )
   payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
   ```
2. **Approval Binding:** `POST /actions/{action_id}/approve` accepts an optional/recommended `expected_payload_hash` from the UI and always records `approved_payload_hash = proposal.payload_hash` on `ApprovalRecord`. If the client's `expected_payload_hash` does not match current `proposal.payload_hash`, approval fails with `409 Conflict`.
3. **Execution Re-verification:** Before calling any `ActionAdapter`, `ExecutionEngine` recomputes `payload_hash` from the proposal and asserts `recomputed == proposal.payload_hash == approval_record.approved_payload_hash`.

---

## 3. Audit Logging Design (`agent_system` + `src/audit/`)

All Phase 8 lifecycle milestones emit immutable `AuditEvent` records with `correlation_id`, `task_id`, `action_id`, `user_id`, `role`, and `sanitize_audit_metadata(...)` (no raw PII, no JWTs, no full customer transaction dumps):

| Proposed `AuditEventType` | Trigger |
|---|---|
| `decision_evaluated` | `DecisionEngine` classifies `AggregatedTaskResult`. |
| `action_proposed` | `ActionPlanner` creates an `ActionProposal` and `PolicyEvaluator` accepts it. |
| `action_policy_denied` | `PolicyEvaluator` blocks a restricted, unauthorized, or out-of-scope proposal. |
| `action_approved` | Authorized human approves an `ActionProposal` (records `approver_user_id`, `approved_payload_hash`). |
| `action_rejected` | Authorized human rejects an `ActionProposal` (records reason). |
| `action_expired` | Proposal expires before approval or execution. |
| `action_cancelled` | Proposal cancelled before execution. |
| `action_execution_started` | Lock acquired and pre-execution revalidation passed. |
| `action_execution_completed` | Adapter + `VerificationEngine` succeeded (`completed`). |
| `action_execution_failed` | Adapter, timeout, tamper check, or cancellation failed (`failed`). |
| `action_verification_required` | Post-execution check ambiguous (`verification_required`). |
