# PHASE 8 — APPROVAL AND AUTHORIZATION MATRIX

**Status:** Design & Planning Only  
**Canonical Roles:** `admin`, `risk_analyst`, `business_analyst`, `customer`, `unassigned` (verified from `src/identity/models.py` `DashboardRole`; note: `risk_fraud` is NOT a valid role).

---

## 1. Role-Based Action & Approval Authority Matrix

| Dashboard Role | Permitted Scopes | Can Trigger Proposal Via NEXUS? | Can Approve Tier 1 (`low` risk) | Can Approve Tier 2 (`medium`/`high` risk) | Can Execute Approved Actions? | Restricted Actions (Tier 3) |
|---|---|---|---|---|---|---|
| **`admin`** | `admin_scope` | Yes (all allowlisted actions) | Yes | Yes (cannot self-approve if `requester_user_id == approver_user_id`) | Yes (revalidated at execution) | **DENIED (Hard Block)** |
| **`risk_analyst`** | `risk_scope` | Yes (`flag_transaction_for_review`, `create_fraud_case`, `escalate_account_review`, `generate_financial_report` within risk scope) | Yes (within `risk_scope`) | Yes, **only** if `approver_user_id != requester_user_id` and target is within `risk_scope` | Yes (for approved `risk_scope` actions) | **DENIED (Hard Block)** |
| **`business_analyst`** | `business_scope` | Yes (`generate_business_report`, `generate_financial_report` within `business_scope`) | Yes (within `business_scope`) | **DENIED** (cannot propose or approve `SHERLOCK`/fraud/escalation actions) | Yes (for approved `business_scope` report actions) | **DENIED (Hard Block)** |
| **`customer`** | `none` | **DENIED** | **DENIED** | **DENIED** | **DENIED** | **DENIED (Hard Block)** |
| **`unassigned`** | `none` | **DENIED** | **DENIED** | **DENIED** | **DENIED** | **DENIED (Hard Block)** |

---

## 2. Per-Action Authorization Details

| `action_type` | Allowed Proposing Roles | Allowed Approving Roles | Self-Approval Allowed? | Mandatory TTL (Default) |
|---|---|---|---|---|
| `generate_financial_report` | `admin`, `risk_analyst`, `business_analyst` | `admin`, `risk_analyst` (risk scope), `business_analyst` (business scope) | Configurable (`False` by default for strict HITL; `True` optional for Tier 1 only) | 24 hours |
| `generate_business_report` | `admin`, `business_analyst` | `admin`, `business_analyst` | Configurable (`False` by default for strict HITL; `True` optional for Tier 1 only) | 24 hours |
| `flag_transaction_for_review` | `admin`, `risk_analyst` | `admin`, `risk_analyst` | **NO — Strictly Prohibited** | 12 hours |
| `create_fraud_case` | `admin`, `risk_analyst` | `admin`, `risk_analyst` | **NO — Strictly Prohibited** | 12 hours |
| `escalate_account_review` | `admin`, `risk_analyst` | `admin` or peer `risk_analyst` | **NO — Strictly Prohibited** | 4 hours |

---

## 3. Fail-Closed Authorization Rules

1. **Active Account Required:** Any caller with `account_status != active` is rejected at `IdentityResolver` and `PolicyEvaluator`.
2. **Scope Isolation:** A `business_analyst` can never approve or execute a `risk_scope` action, and a `risk_analyst` can never approve or execute a `business_scope`-only action (such as `generate_business_report`).
3. **Separation of Duties (SoD):** For all Tier 2 sensitive actions (`flag_transaction_for_review`, `create_fraud_case`, `escalate_account_review`), the approving user's `user_id` MUST differ from the requesting user's `user_id` (`approver_user_id != requester_user_id`). Even an `admin` cannot self-approve a Tier 2 sensitive action.
4. **No Client/LLM Overrides:** `requester_user_id`, `requester_role`, `approver_user_id`, `approver_role`, and `permitted_scope` are derived exclusively from the verified Supabase JWT and server-side profile resolution.
5. **Rejection Is Terminal:** Once an authorized approver rejects an action proposal, it transitions to `rejected` and can never be re-approved or executed; a new task/proposal must be initiated if circumstances change.
