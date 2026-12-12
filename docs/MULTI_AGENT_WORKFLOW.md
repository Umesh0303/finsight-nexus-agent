# FinSight AI — Multi-Agent Workflow Specification

This document details the official 23-step end-to-end workflow implemented via **LangGraph** (`StateGraph`) under **NEXUS** orchestration, including parallel/sequential routing, validation, human-in-the-loop (HITL) pauses, and failure handling.

---

## 1. End-to-End Sequence Diagram

```
Dashboard User        FastAPI Gateway       NEXUS (Orchestrator)     Sub-Agents (F/S/A)     Permission Layer     Supabase / RAG
      │                      │                       │                       │                     │                   │
      │──(1) POST request───>│                       │                       │                     │                   │
      │   (+ Supabase JWT)   │                       │                       │                     │                   │
      │                      │──(2-3) Auth & Role───>│ (or 403 Reject)       │                     │                   │
      │                      │──(5) Dispatch────────>│                       │                     │                   │
      │                      │                       │──(6-7) Intent, Plan,  │                     │                   │
      │                      │                       │   Permitted Agents    │                     │                   │
      │                      │                       │──(8) Fan-out Tasks───>│                     │                   │
      │                      │                       │   (Parallel / Seq)    │──(9) Tool Request──>│                   │
      │                      │                       │                       │                     │──(10) RLS Query──>│
      │                      │                       │                       │<─Permitted Data─────│<──Rows / Docs─────│
      │                      │                       │<─(11) Typed Outputs───│                     │                   │
      │                      │                       │──(12-14) Aggregate,   │                     │                   │
      │                      │                       │   Validate & Retry    │                     │                   │
      │                      │                       │──(15-17) Action Plan  │                     │                   │
      │                      │                       │   & Policy Check      │                     │                   │
      │<─(18) Pending HITL ──│<──Interrupt/Pause─────│                       │                     │                   │
      │──(18b) Approve/Reject│                       │                       │                     │                   │
      │                      │──Resume Checkpoint───>│                       │                     │                   │
      │                      │                       │──(19-20) Execute & Verify Approved Action   │                   │
      │                      │                       │──(21) Persist Results & Audit Logs─────────>│                   │
      │<─(22) Unified JSON───│<──Final Response──────│                       │                     │                   │
```

---

## 2. Step-by-Step Execution Mapping (Steps 1–23)

| Step | Phase / Node | Owner | Behavior & Output |
| :--- | :--- | :--- | :--- |
| **1–4** | Auth & Role Gate | `src/api/`, `src/identity/` | Verify Supabase JWT; resolve trusted `dashboard_role`. If `customer` or invalid/missing role, return `403 Forbidden`, log to `audit_logs`, and end. |
| **5–6** | Intent & Task Planning | `NEXUS` (`planner_node`) | Classify intent, extract entities/timeframes, decompose into independent and dependent sub-tasks. |
| **7** | Agent Selection & Permission Check | `NEXUS` (`router_node`) + `src/permissions/` | Filter candidate sub-agents (`FINN`, `SHERLOCK`, `ATLAS`) against the caller's role and agent health/availability. Only necessary, permitted agents are selected. |
| **8** | Task Execution | `FINN`, `SHERLOCK`, `ATLAS` | Independent tasks run in parallel via LangGraph `Send`; dependent tasks run sequentially after upstream outputs arrive. |
| **9–10** | Controlled Data Retrieval | `src/tools/` + `src/permissions/` | Sub-agents invoke typed backend tools. The Permission & Identity Control Layer runs the 10-step check, enforces RLS, redacts disallowed fields, and logs every access. |
| **11–14** | Aggregation & Sufficiency Validation | `NEXUS` (`validator_node`) + `src/validation/` | Combine outputs; check schema validity, evidence sufficiency, and cross-agent conflicts. If insufficient/conflicting, trigger a bounded retry (max 1–2 retries) or record explicit `limitations`. |
| **15–17** | Decision & Action Planner | `NEXUS` (`action_planner_node`) + `src/approvals/` | Determine if an action is needed. If yes, build a structured `ActionPlan` and validate policy authorization for the user's role. |
| **18** | Human Approval (HITL) | `src/approvals/` + LangGraph `interrupt` | If the action requires human sign-off, persist checkpoint, create `approval_requests` row, and pause. Return `pending_approval` state to the dashboard. |
| **19–20** | Execution & Verification | `src/execution/` | Upon approval, resume graph, execute action idempotently with `idempotency_key`, and verify post-execution state. |
| **21–23** | Persistence & Unified Response | `src/audit/`, `src/reporting/` | Save final response, execution trace, and audit logs; return unified structured response to the dashboard. |

---

## 3. Edge Cases, Failure Modes & Recovery

| Scenario | Handling Strategy |
| :--- | :--- |
| **Sub-Agent Timeout / LLM Error** | Retry transient errors with exponential backoff (max 3). If still failing, mark agent task `failed`, record in `limitations`, and let NEXUS synthesize partial results if sufficient (or fail gracefully with `503`/partial report). |
| **Missing Evidence / Empty Data** | NEXUS `validator_node` detects missing evidence and **forbids fabrication**. Response explicitly states what data was unavailable or restricted by scope. |
| **Conflicting Findings** (e.g., FINN sees normal cashflow while SHERLOCK flags velocity spike) | NEXUS preserves both perspectives in `validation_report.conflicts`, lowers automated confidence, and recommends human investigation rather than suppressing either signal. |
| **Approval Rejected or Expired** | Workflow transitions to `rejected` / `expired`, skips Steps 19–20, records decision in `audit_logs`, and returns analytical findings with `action_status: "rejected"`. |
| **Action Execution Error** | `src/execution/` catches failure, marks `action_executions.status = "failed"`, logs error, and surfaces remediation guidance to the dashboard without retrying non-idempotent mutations blindly. |
| **Unauthorized Sub-Agent Implied by Query** (e.g., Business Analyst asks for fraud investigation) | NEXUS omits `SHERLOCK` during Step 7 and includes a clear policy notice: *"Fraud investigation data is restricted to Risk & Fraud or Admin roles."* |
