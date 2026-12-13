# PHASE 8 — DECISION ENGINE, ACTION PLANNER & HUMAN-IN-THE-LOOP ARCHITECTURE AND IMPLEMENTATION PLAN

**Status:** Design & Planning Only (No Phase 8 code implemented)  
**Baseline Commit:** `e3f7ac119f20c117d78c0e86cdb39b5c7d482ada` (`Phase 7 complete - Multi-Agent Communication and Validation`)  
**Target Architecture:** 1 Main Agent (`NEXUS`) + 3 Sub-Agents (`FINN`, `SHERLOCK`, `ATLAS`)

---

## 1. Architectural Principles & Preserved Boundaries

Phase 8 extends the FinSight AI Multi-Agent System from read-only validated intelligence (Phases 2–7) into **controlled, auditable decision-making, human-in-the-loop (HITL) approval, and safe action execution**.

The following architectural invariants from Phases 0–7 are strictly preserved:

1. **Exact 1 + 3 Agent Topology:** `NEXUS` remains the sole autonomous orchestrator; `FINN`, `SHERLOCK`, and `ATLAS` remain the only three sub-agents. Sub-agents never invoke one another or execute external actions directly.
2. **Trusted Identity & Fail-Closed Security:** Every decision, proposal, approval, and execution request relies exclusively on server-resolved `IdentityContext` (`DashboardRole`, `DataScope`, `user_id`, `account_status`) from `src/identity/` and `PermissionEngine` (`src/permissions/controller.py`). Client-supplied or LLM-supplied roles, user IDs, customer IDs, or permissions are never trusted.
3. **Deterministic Authority Over LLMs:** Gemini may assist with natural-language explanation or summarization of decisions/proposals, but **deterministic Python rules** exclusively govern action eligibility, risk classification, policy evaluation, approval enforcement, execution authorization, and verification.
4. **Strict Action Allowlist & Restricted Action Lockout:** High-impact / irreversible financial operations (account freeze/unfreeze, transaction reversal, money transfers, payment authorization, ownership/balance/permission changes, record deletion) are permanently classified as **RESTRICTED / UNSUPPORTED** and cannot be executed even if a human attempts to approve them.
5. **No Database Migrations Applied Yet:** Target persistence schemas under `agent_system` are specified for future deployment; Phase 8 initial implementation uses repository interfaces with safe in-memory / mock execution adapters before production DB wiring.

---

## 2. End-to-End Phase 8 Data & Control Flow

```text
Phase 7: AggregatedTaskResult (validated findings, conflicts, data_sources, confidence, limitations)
   │
   ▼
[A] Deterministic Decision Engine (src/agents/nexus/decision_engine.py)
   │  Evaluates confidence, severity, evidence, unresolved conflicts, mock provenance
   │  Outputs: DecisionOutcome (informational_only | recommendation_only | action_proposal_recommended)
   ▼
[B] Action Planner (src/agents/nexus/action_planner.py)
   │  Converts DecisionOutcome -> ActionProposal (action_id, payload_hash, idempotency_key, ttl, criteria)
   ▼
[C] Risk & Policy Evaluator (src/approvals/policy_evaluator.py)
   │  Checks IdentityContext, PermissionEngine, DataScope, Action Allowlist, Risk Tier
   │  Rejects restricted/unauthorized/unverified proposals (fail-closed)
   ▼
[D] Human-in-the-Loop Approval Engine (src/approvals/engine.py)
   │  Stores proposal in pending_approval -> TaskStatus.AWAITING_APPROVAL
   │  Enforces role policy, payload_hash match, expiration, no self-approval on sensitive actions
   ▼
[E] Controlled Action Execution Engine (src/execution/engine.py)
   │  Revalidates IdentityContext + PermissionEngine + payload_hash + TTL + concurrency lock
   │  Executes via allowlisted ActionAdapter (MockActionAdapter initially) -> ApprovedToolGateway
   ▼
[F] Verification Engine (src/execution/verifier.py)
   │  Checks execution result against ActionProposal.verification_criteria
   │  Marks completed | failed | verification_required; writes immutable AuditEvent
```

---

## 3. Core Component Designs

### A. Deterministic Decision Engine (`src/agents/nexus/decision_engine.py`)
- **Input:** `AggregatedTaskResult` (from Phase 7 `src/validation/aggregator.py`), `IdentityContext`, and task intent (`IntentCategory`).
- **Evaluation Rules:**
  1. **Mock / Synthetic Guard:** If `contains_mock_data=True`, the engine flags proposals as simulation/mock-scoped (`is_mock=True`) and blocks any production action classification.
  2. **Conflict & Confidence Gate:** If `unresolved_conflicts` exist on critical metrics or `overall_confidence` falls below configurable rule thresholds, the engine downgrades to `recommendation_only` or `informational_only` rather than proposing an action.
  3. **Rule-Based Classification:** Distinguishes strictly between:
     - `informational_only`: Pure reporting/KPI queries (no state change needed).
     - `recommendation_only`: Advisory insights without a concrete allowlisted action target.
     - `action_proposal_recommended`: High-evidence findings matching an explicit allowlisted action trigger (e.g., `SHERLOCK` anomaly cluster with traceable `transaction_id`s triggering `flag_transaction_for_review` or `create_fraud_case`).
- **Output:** `DecisionResult` capturing `decision_type`, `rationale`, `supporting_evidence_refs`, `confidence`, `limitations`, and `recommended_action_types`.

### B. Action Planner (`src/agents/nexus/action_planner.py`)
- **Responsibility:** Translates `DecisionResult` (`action_proposal_recommended`) into one or more validated `ActionProposal` Pydantic models.
- **Required Fields on `ActionProposal`:**
  - `action_id` (UUID)
  - `task_id`, `correlation_id` (propagated from `AggregatedTaskResult` / `IdentityContext`)
  - `action_type` (allowlisted enum only)
  - `description` & `business_justification`
  - `source_agent` (`AgentName`: `finn`, `sherlock`, `atlas`, or `nexus`) & `supporting_evidence`
  - `target_resource_type`, `target_resource_id`, `permitted_scope` (`DataScope`)
  - `risk_level` (`low`, `medium`, `high`, `restricted`)
  - `required_permission` & `approval_requirement` (`none`, `single_approver`, `dual_control_or_admin`)
  - `payload` (canonicalized dict) & `payload_hash` (SHA-256 hex digest of canonical JSON)
  - `expected_outcome`, `potential_impact`
  - `created_at_utc`, `expires_at_utc`
  - `idempotency_key` (deterministic key scoped to `task_id` + `action_type` + `target_resource_id` + `payload_hash`)
  - `verification_criteria` (structured post-execution assertions)
- **Validation:** Proposals are schema-validated and checked against the Action Type Matrix before entering the approval queue.

### C. Risk & Policy Evaluator (`src/approvals/policy_evaluator.py`)
- **Responsibility:** Central fail-closed gate before a proposal enters `pending_approval` and again before execution.
- **Checks:**
  1. Verifies `IdentityContext` is active (`account_status == active`) and role is not `customer` or `unassigned`.
  2. Rejects any `action_type` classified as `RESTRICTED / UNSUPPORTED` immediately—no human override possible.
  3. Invokes `PermissionEngine` (`src/permissions/controller.py`) to confirm role-to-agent and role-to-scope (`admin_scope`, `risk_scope`, `business_scope`) alignment.
  4. Validates `target_resource_id` falls within the caller's authorized customer/merchant scope.
  5. Assigns mandatory approval policy (`ApprovalPolicy`) based on `risk_level` and `DashboardRole`.
  6. Fails closed on any missing field, expired timestamp, or scope mismatch.

### D. Human-in-the-Loop Approval Engine (`src/approvals/engine.py`)
- **Responsibility:** Manages the approval queue, decision recording, and lifecycle transitions.
- **States Supported:** `pending_approval`, `approved`, `rejected`, `expired`, `cancelled`, `executing`, `completed`, `failed`, `verification_required`.
- **Invariants:**
  - Only authenticated humans with an authorized role in `APPROVAL_AUTHORIZATION_MATRIX` may approve or reject.
  - Self-approval prevention: For sensitive actions (`medium`/`high` risk), `approver_user_id != requester_user_id` is strictly enforced.
  - Payload integrity: Approval records store `approved_payload_hash`; any mutation invalidates approval.
  - Expiration: Proposals past `expires_at_utc` automatically transition to `expired` and cannot be approved or executed.
  - Idempotency: Duplicate approval/rejection calls return deterministic conflict/idempotent responses without re-triggering execution.

### E. Controlled Action Execution Engine (`src/execution/engine.py`)
- **Responsibility:** Executes only `approved`, unexpired, policy-verified `ActionProposal` records.
- **Execution Safeguards:**
  1. Re-resolves/revalidates `IdentityContext` and `PermissionEngine` immediately before dispatch.
  2. Recomputes `payload_hash` and confirms exact match with `approved_payload_hash`.
  3. Acquires an async per-`action_id` and per-`idempotency_key` execution lock to prevent concurrent double-execution.
  4. Routes execution strictly through an allowlisted `ActionAdapterRegistry` (with `MockActionAdapter` for initial testing) and `ApprovedToolGateway`—never arbitrary SQL or LLM-generated commands.
  5. Enforces configurable `timeout_seconds`, `asyncio.CancelledError` propagation, and bounded retry policy for transient adapter errors only (never retrying non-idempotent or permission failures).

### F. Verification Engine (`src/execution/verifier.py`)
- **Responsibility:** Evaluates post-execution state against `ActionProposal.verification_criteria`.
- **Outcomes:**
  - All criteria satisfied -> transitions action to `completed` and emits `AuditEvent`.
  - Adapter failed / timed out -> transitions action to `failed`.
  - Adapter reported success but post-check state is ambiguous or partial -> transitions action to `verification_required` for human review, preventing silent false-success reporting.

---

## 4. Proposed Module Layout

```text
src/
├── agents/nexus/
│   ├── decision_engine.py     # [NEW Phase 8] Deterministic DecisionEngine & DecisionResult
│   ├── action_planner.py      # [NEW Phase 8] ActionPlanner & ActionProposal builder
│   └── orchestrator.py        # [EXTEND Phase 8] Wire DecisionEngine & ActionPlanner after aggregation
├── approvals/                 # [POPULATE Phase 8 - package exists from Phase 1]
│   ├── __init__.py
│   ├── schemas.py             # ActionProposal, ApprovalDecisionRequest, ApprovalRecord, ActionStatus
│   ├── policy_evaluator.py    # Risk & Policy Evaluator (fail-closed, integrates PermissionEngine)
│   ├── repository.py          # Abstract ApprovalRepository + InMemoryApprovalRepository
│   └── engine.py              # HITL ApprovalEngine (approve, reject, expire, cancel, query)
├── execution/                 # [POPULATE Phase 8 - package exists from Phase 1]
│   ├── __init__.py
│   ├── schemas.py             # ExecutionRequest, ExecutionOutcome, VerificationResult
│   ├── adapters.py            # ActionAdapter protocol, AllowlistedAdapterRegistry, MockActionAdapter
│   ├── engine.py              # ControlledActionExecutionEngine (locks, revalidation, timeouts)
│   └── verifier.py            # VerificationEngine
└── api/v1/
    └── actions.py             # [NEW Phase 8] Action proposal, approval, rejection & execution endpoints
```

---

## 5. Proposed API v1 Endpoints (`src/api/v1/actions.py`)

All endpoints require verified Supabase JWT authentication (`get_current_identity`), correlation ID propagation, and fail-closed `PermissionEngine` checks:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/agent/tasks/{task_id}/actions` | List action proposals generated for a task (scoped to authorized user/role). |
| `GET` | `/api/v1/agent/actions/{action_id}` | Retrieve full action proposal, payload hash, current status, and verification result. |
| `POST` | `/api/v1/agent/actions/{action_id}/approve` | Submit human approval (validates role, self-approval rule, TTL, and `payload_hash`). |
| `POST` | `/api/v1/agent/actions/{action_id}/reject` | Submit human rejection with mandatory reason; permanently blocks execution. |
| `POST` | `/api/v1/agent/actions/{action_id}/cancel` | Cancel a `pending_approval` or `approved` (pre-execution) action proposal. |
| `POST` | `/api/v1/agent/actions/{action_id}/execute` | Trigger controlled execution of an `approved` action (or auto-dispatch after approval if configured). |

---

## 6. Proposed `agent_system` PostgreSQL Tables (Design Only — Not Applied)

No migrations are created or applied in Phase 8 design. When database persistence is enabled in a later phase, the `agent_system` schema will add:

1. `agent_system.action_proposals` — `action_id` (PK), `task_id`, `correlation_id`, `requester_user_id`, `requester_role`, `source_agent`, `action_type`, `risk_level`, `permitted_scope`, `target_resource_type`, `target_resource_id`, `payload_json`, `payload_hash`, `idempotency_key` (UNIQUE), `status`, `expires_at_utc`, `created_at_utc`, `is_mock`.
2. `agent_system.action_approvals` — `approval_id` (PK), `action_id` (FK), `decision` (`approved` | `rejected`), `approver_user_id`, `approver_role`, `approved_payload_hash`, `decision_reason`, `decided_at_utc`.
3. `agent_system.action_executions` — `execution_id` (PK), `action_id` (FK), `executor_user_id`, `adapter_name`, `execution_status`, `verification_status`, `result_summary_json`, `error_detail`, `started_at_utc`, `completed_at_utc`.

---

## 7. Integration with Phases 2–7

- **Phase 2 (`src/identity/`, `src/permissions/`, `src/tools/gateway.py`):** Reused directly without modification; `PolicyEvaluator` and `ExecutionEngine` call `PermissionEngine` before queuing and immediately before execution.
- **Phase 3 (`src/agents/nexus/orchestrator.py`, `src/schemas/tasks.py`):** `TaskStatus.AWAITING_APPROVAL` already exists and is transitioned when NEXUS produces an `ActionProposal` requiring HITL sign-off.
- **Phases 4–6 (`FINN`, `SHERLOCK`, `ATLAS`):** Remain strictly analytical sub-agents. Their structured findings and evidence IDs feed `DecisionEngine`, but none of them can create approvals or execute actions.
- **Phase 7 (`src/validation/aggregator.py`):** `AggregatedTaskResult` is the sole validated input to `DecisionEngine`, ensuring unvalidated or conflicting outputs cannot trigger silent actions.
