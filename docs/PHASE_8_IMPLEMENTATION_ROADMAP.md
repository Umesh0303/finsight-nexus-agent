# PHASE 8 — IMPLEMENTATION ROADMAP

**Status:** Design & Planning Only (Implementation begins only after user approval of Phase 8 design)  
**Baseline:** Phase 7 (`e3f7ac119f20c117d78c0e86cdb39b5c7d482ada`, 178+ tests passing across Phases 1–7).

---

## 1. Dependency & Implementation Order

| Step | Component | Dependencies | Target Files |
|---|---|---|---|
| **Step 1** | **Core Schemas & Action Catalog** | Phase 2 `DashboardRole`, `DataScope`, `AgentName`; Phase 7 `AggregatedTaskResult` | `src/approvals/schemas.py`, `src/execution/schemas.py` |
| **Step 2** | **Risk & Policy Evaluator** | Step 1 schemas, `PermissionEngine` (`src/permissions/controller.py`), `IdentityContext` | `src/approvals/policy_evaluator.py` |
| **Step 3** | **Deterministic Decision Engine & Action Planner** | Step 1–2, `src/agents/nexus/schemas.py` | `src/agents/nexus/decision_engine.py`, `src/agents/nexus/action_planner.py` |
| **Step 4** | **Approval Repository & HITL Approval Engine** | Step 1–2, `src/audit/service.py` (`AuditEventType` extensions) | `src/approvals/repository.py`, `src/approvals/engine.py` |
| **Step 5** | **Allowlisted Action Adapters & Mock Adapter** | Step 1, `ApprovedToolGateway` | `src/execution/adapters.py` |
| **Step 6** | **Controlled Execution Engine & Verification Engine** | Step 2, 4, 5 | `src/execution/engine.py`, `src/execution/verifier.py` |
| **Step 7** | **NEXUS Orchestrator & FastAPI v1 Integration** | Step 3–6, `src/agents/nexus/orchestrator.py`, `src/api/v1/router.py` | `src/agents/nexus/orchestrator.py`, `src/api/v1/actions.py`, `src/api/dependencies.py` |
| **Step 8** | **Comprehensive Unit, Security & Concurrency Tests** | Steps 1–7 | `tests/phase8/` |

---

## 2. Mock Execution Adapter Strategy (Initial Phase 8 Implementation)

- Initial Phase 8 implementation **MUST NOT** mutate live FinSight Supabase customer/financial tables.
- All allowlisted actions (`generate_financial_report`, `generate_business_report`, `flag_transaction_for_review`, `create_fraud_case`, `escalate_account_review`) will initially execute against `MockActionAdapter` implementing the `ActionAdapter` protocol.
- Every `MockActionAdapter` outcome must explicitly set `is_mock=True` and `execution_mode="mock_adapter"` in `ExecutionOutcome` and `AuditEvent` metadata so synthetic execution is never mistaken for production side effects.
- Production adapters in a future phase will implement the exact same `ActionAdapter` interface and route through `ApprovedToolGateway`.

---

## 3. Testing Strategy (`tests/phase8/`)

1. **Decision & Planner Determinism Tests:**
   - Verify `informational_only` vs `recommendation_only` vs `action_proposal_recommended`.
   - Verify `unresolved_conflicts` or low confidence blocks automatic action proposals.
   - Verify Gemini cannot override or invent `action_type` or `target_resource_id`.
2. **Restricted Action Lockout Tests:**
   - Explicitly test all 9 restricted action categories (account freeze/unfreeze, transaction reversal, money transfer, payment auth, ownership change, balance modification, record deletion, permission change, arbitrary SQL) are rejected at Planner, PolicyEvaluator, ApprovalEngine, and ExecutionEngine—even for `admin`.
3. **Role & Separation-of-Duties Tests:**
   - Test `admin`, `risk_analyst`, `business_analyst`, `customer`, `unassigned` across all 5 allowlisted actions.
   - Verify self-approval is rejected for Tier 2 actions (`flag_transaction_for_review`, `create_fraud_case`, `escalate_account_review`).
   - Verify cross-scope approval (`business_analyst` approving `risk_scope`) fails closed.
4. **Integrity, Expiration & Concurrency Tests:**
   - Verify payload mutation invalidates `payload_hash` and aborts execution.
   - Verify expired proposals transition to `expired` and cannot be approved/executed.
   - Verify concurrent `execute` calls run the adapter **exactly once** via `asyncio.Lock` and `idempotency_key`.
   - Verify `asyncio.CancelledError` during execution cleans up locks and marks the action `failed`.
   - Verify `VerificationEngine` routes ambiguous post-checks to `verification_required`.

---

## 4. Unresolved Questions / Decisions for User Confirmation Before Implementation

1. **Tier 1 Self-Approval Policy:** Should Tier 1 low-risk report actions (`generate_financial_report`, `generate_business_report`) allow self-approval by the requesting analyst, or require a second human approver like Tier 2 actions? (Design defaults to `False` / configurable).
2. **Auto-Execute on Approval vs Explicit Execute Call:** Should `POST /api/v1/agent/actions/{action_id}/approve` immediately dispatch `ExecutionEngine` (with an optional `auto_execute=True` flag), or require a separate `POST .../execute` call?
3. **Default Approval TTLs:** Confirm whether 24h (Tier 1), 12h (`flag_transaction_for_review` / `create_fraud_case`), and 4h (`escalate_account_review`) match FinSight operational SLAs.
