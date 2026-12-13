# PHASE 8 — ACTION TYPE AND RISK MATRIX

**Status:** Design & Planning Only  
**Rule:** Allowlist-only execution. Any action not explicitly listed as supported and allowlisted is **DENIED BY DEFAULT**.

---

## 1. Action Classification Tiers

| Tier | Description | Approval Requirement | Execution Behavior |
|---|---|---|---|
| **Tier 0 — Read-Only** | Analytical queries, KPI computation, evidence retrieval (`FINN`, `SHERLOCK`, `ATLAS`). | None (already governed by Phase 2 `PermissionEngine`). | Executed during Phases 4–7 analysis; not routed as Phase 8 actions. |
| **Tier 1 — Reversible Low-Risk** | Non-destructive workflow/reporting actions that do not alter customer balances, statuses, or permissions. | Single authorized human approval (or configurable role-scoped approval; self-approval allowed only if explicitly permitted by role policy for non-sensitive reports). | Executed via allowlisted `ActionAdapter` (`MockActionAdapter` in Phase 8). |
| **Tier 2 — Sensitive Operational** | Actions that create formal compliance/fraud investigation records or escalate accounts for human review. Reversible, but high operational impact. | Mandatory authorized human approval; **self-approval strictly prohibited** (`approver_user_id != requester_user_id`). | Executed only after `PolicyEvaluator` + `ApprovalEngine` + pre-execution revalidation. |
| **Tier 3 — Restricted / Unsupported** | Destructive, financial-movement, or privilege-altering operations. | **N/A — CANNOT BE APPROVED OR EXECUTED.** | **Hard-blocked at Planner, PolicyEvaluator, ApprovalEngine, and ExecutionEngine.** |

---

## 2. Explicit Supported Action Catalog (Allowlisted)

| `action_type` | Tier / Risk Level | Source Agent(s) | Description | Reversible? | Required Scope | Verification Criteria |
|---|---|---|---|---|---|---|
| `generate_financial_report` | Tier 1 (`low`) | `FINN`, `NEXUS` | Generate a structured customer/portfolio financial summary artifact. | Yes | `business_scope`, `risk_scope`, or `admin_scope` | Report artifact ID created; checksum & record count match proposal. |
| `generate_business_report` | Tier 1 (`low`) | `ATLAS`, `NEXUS` | Generate a merchant performance / segmentation BI report artifact. | Yes | `business_scope` or `admin_scope` | Report artifact ID created; merchant scope matches proposal. |
| `flag_transaction_for_review` | Tier 2 (`medium`) | `SHERLOCK`, `NEXUS` | Attach an investigation review flag to specific `transaction_id`(s) for analyst triage. Does **not** block or reverse the transaction. | Yes (unflag) | `risk_scope` or `admin_scope` | Target `transaction_id`(s) show `review_flagged=True` and case/flag reference ID. |
| `create_fraud_case` | Tier 2 (`high`) | `SHERLOCK`, `NEXUS` | Open a formal fraud investigation case referencing validated `SHERLOCK` evidence and risk score. | Yes (close case) | `risk_scope` or `admin_scope` | Case ID exists in case store with matching `correlation_id` and evidence refs. |
| `escalate_account_review` | Tier 2 (`high`) | `SHERLOCK`, `FINN`, `NEXUS` | Escalate a customer account to senior risk/compliance review queue. Does **not** freeze or restrict the account. | Yes (de-escalate) | `risk_scope` or `admin_scope` | Escalation ticket ID recorded with `status=open` and `target_account_id`. |

---

## 3. Permanently Restricted & Unsupported Actions (Hard Lockout)

The following actions are **permanently prohibited** in Phase 8. Even if a client, LLM, or human administrator attempts to submit or approve one, the system **MUST fail closed** and reject the proposal:

| Prohibited Action | Classification | Rationale |
|---|---|---|
| **Account freezing / unfreezing** | `RESTRICTED / UNSUPPORTED` | Direct customer access denial; requires dedicated core-banking authorization outside AI agent scope. |
| **Transaction reversal / chargeback execution** | `RESTRICTED / UNSUPPORTED` | Irreversible or regulated financial settlement mutation. |
| **Money transfers / disbursements** | `RESTRICTED / UNSUPPORTED` | Direct funds movement; prohibited for autonomous or semi-autonomous agent execution. |
| **Payment authorization / capture** | `RESTRICTED / UNSUPPORTED` | Direct financial commitment; outside FinSight AI read/advisory/triage boundary. |
| **Changing account ownership** | `RESTRICTED / UNSUPPORTED` | Legal/KYC identity mutation; high fraud/takeover risk. |
| **Modifying account balances** | `RESTRICTED / UNSUPPORTED` | Ledger integrity violation; balances are immutable to the agent system. |
| **Deleting financial records** | `RESTRICTED / UNSUPPORTED` | Audit & regulatory compliance violation (SOX/PCI/AML retention). |
| **Changing customer permissions or roles** | `RESTRICTED / UNSUPPORTED` | Privilege escalation risk; `public.profiles` and `app_user_role` are read-only to agents. |
| **Arbitrary SQL / dynamic code execution** | `RESTRICTED / UNSUPPORTED` | Injection & RLS bypass prevention. |

> **Mandatory Safety Rule:** Human approval **never** upgrades a `RESTRICTED / UNSUPPORTED` action into an executable action. `PolicyEvaluator`, `ApprovalEngine`, and `ExecutionEngine` each independently reject restricted action types.
