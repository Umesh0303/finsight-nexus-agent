# FinSight AI — Security & Permission Architecture

**Core Principle:** Defense-in-depth, fail-closed authorization. Neither the frontend nor the LLM is ever trusted with identity, roles, customer IDs, permissions, or raw SQL.

---

## 1. Threat Model & Trust Boundaries

| Trust Boundary | Untrusted Inputs | Trusted Enforcement Mechanism |
| :--- | :--- | :--- |
| **Client → API Gateway** | HTTP headers (`X-User-Role`, etc.), JSON body `user_id` / `customer_id` / `role` | Verified **Supabase Auth JWT** (`Authorization: Bearer <token>`); server-side role lookup. |
| **NEXUS → Sub-Agents** | LLM-generated plan text or tool arguments | Typed `AgentContext` & `ScopeContext` injected by the runtime, not editable by LLM prompts. |
| **Agents → Data Sources** | LLM tool calls, RAG-retrieved text (prompt injection risk) | **Permission & Identity Control Layer** + strictly typed parameterized repository tools + **Supabase RLS**. |
| **Decision → Execution** | LLM-proposed action recommendations | Policy authorization engine + **Human-in-the-Loop (HITL)** approval + idempotent execution verifier. |

---

## 2. Permission & Identity Control Layer (10-Step Pipeline)

Every customer data request from `NEXUS`, `FINN`, `SHERLOCK`, or `ATLAS` must pass through `src/permissions/controller.py` before reaching `src/data_access/` or `src/integrations/`:

```
Agent Tool Call (tool_name, customer_ids, requested_fields, time_window)
   │
   ▼
[1] Authenticate Requesting User ──(Invalid/Expired JWT)──> 401 Unauthorized + Audit
   │
   ▼
[2] Resolve Trusted Identity & Dashboard Role ──(Role = customer / unknown)──> 403 Forbidden + Audit
   │
   ▼
[3] Identify Requesting Agent (Runtime-signed AgentContext)
   │
   ▼
[4] Validate Agent Permissions (Role->Agent RBAC & Agent->Tool Allowlist) ──> Deny + Audit
   │
   ▼
[5] Validate Customer Data Access Scope (admin_scope | risk_scope | business_scope) ──> Deny + Audit
   │
   ▼
[6] Validate Requested Customer Records (Ownership / Case / Cohort eligibility) ──> Deny + Audit
   │
   ▼
[7] Validate Requested Fields (Field allowlist & PII redaction/masking)
   │
   ▼
[8] Retrieve Only Permitted Information (Approved tools + Supabase RLS preserved)
   │
   ▼
[9] Deny Unauthorized Requests (Fail-closed on any partial mismatch)
   │
   ▼
[10] Record Access Attempt & Retrieval Metadata in Immutable Audit Log
```

### Detailed Rules per Step

1. **Authenticate Requesting User:** Validate JWT signature against Supabase JWKS/JWT secret, verify `exp`, `iss`, and `aud`.
2. **Resolve Trusted Identity & Role:** Extract `sub` (`user_id`). Resolve canonical dashboard role (`admin`, `risk_analyst`, `business_analyst`, `customer`, `unassigned`) and `account_status` from `public.profiles` (`app_user_role` enum). **Never** read role from request body, custom headers, or unverified JWT claims. The Risk & Fraud dashboard maps to `risk_analyst`.
3. **Identify Requesting Agent:** The LangGraph runtime injects an immutable `AgentIdentity` (`nexus`, `finn`, `sherlock`, `atlas`) into the tool execution context. An agent cannot impersonate another agent.
4. **Validate Agent Permissions:**
   - Check `(dashboard_role, agent_id)` against the Role-Agent matrix:
     - `customer` & `unassigned`: Denied all.
     - `risk_analyst`: `nexus`, `finn` (`risk_scope`), `sherlock`. Denied `atlas`.
     - `business_analyst`: `nexus`, `finn` (`business_scope`), `atlas`. Denied `sherlock`.
     - `admin`: All 4 agents.
   - Check `(agent_id, tool_name)` against an explicit tool allowlist (e.g., only `SHERLOCK` can call `get_fraud_alerts`; only `ATLAS` can call `get_merchant_metrics`).
5. **Validate Customer Data Access Scope:**
   - `risk_scope`: Permitted to inspect individual customer risk/cashflow indicators tied to alerts or investigations.
   - `business_scope`: Restricted to aggregated analytics, merchant metrics, or anonymized/masked customer segments—no individual account balances or transaction histories.
   - `admin_scope`: Full authorized operational visibility.
6. **Validate Requested Customer Records:** Verify requested `customer_id`(s) are valid, exist within authorized tenant/case boundaries, and do not exceed batch limits (preventing bulk data exfiltration).
7. **Validate Requested Fields:** Apply per-role and per-agent field projections. Sensitive fields (e.g., full account numbers, SSN/tax IDs, raw contact details) are either excluded or masked (`****1234`) before reaching the LLM context.
8. **Retrieve Only Permitted Information:** Execute **only** pre-approved parameterized Python repository methods or Supabase RPCs. Preserve **Supabase RLS** by forwarding the authenticated user's scoped JWT/session context to PostgREST/Postgres so database-level policies remain enforced as a second line of defense.
9. **Deny Unauthorized Requests:** Default-deny policy. Any missing claim, unknown tool, disallowed field, or out-of-scope record raises `PermissionDeniedError`.
10. **Record Audit Logs:** Write an immutable record to `agent_system.audit_logs` containing: `event_id`, `timestamp`, `request_id`, `user_id`, `dashboard_role`, `agent_id`, `tool_name`, `data_scope`, `record_count`, `fields_projected`, `decision` (`ALLOW` | `DENY`), and `denial_reason` (if denied).

**Current implementation boundary:** Customer IDs supplied by task clients
are not trusted scope grants. Non-admin customer-scoped requests are denied
unless the server supplies a resolved customer allowlist, and each requested
ID must belong to it. The current task API has no case/customer scope resolver,
so those requests fail closed until that service and database RLS are
implemented and verified. Business-scope FINN currently has no approved
aggregate financial provider; individual balance and transaction tools are
denied.

---

## 3. Prohibition of Arbitrary SQL & Data Exfiltration

- **No Raw SQL Tools:** Agents do not have a `run_sql` tool. Every query is a typed Python function (e.g., `get_customer_spending_summary(customer_id: UUID, date_range: DateRange)`).
- **Row & Token Caps:** Repository tools enforce hard limits (e.g., `max_rows=100`, `max_date_range_days=365`) to prevent context flooding and data scraping.
- **Prompt Injection Mitigation:** External text (transaction memos, merchant names, RAG documents) is passed to LLMs inside explicit delimiters with system instructions treating data as untrusted, never as executable instructions.

---

## 4. Action Execution & Human-in-the-Loop (HITL) Security

- **Advisory vs. Execution Separation:** Sub-agents (`FINN`, `SHERLOCK`, `ATLAS`) can only *recommend* actions. Only `NEXUS` can assemble a formal `ActionPlan`.
- **Policy Gate:** Before any action executes, `src/approvals/policy.py` checks:
  1. Is the action type in the approved action catalog?
  2. Does the requesting user's `dashboard_role` have authority to initiate this action?
  3. Does the action require HITL approval? (All state-changing financial/account/case actions require explicit human approval.)
- **Approval Integrity:** Approval decisions (`POST /api/v1/approvals/{approval_id}/decision`) require a fresh, authenticated JWT from an authorized reviewer. Self-approval policies or dual-control rules can be configured per action risk tier.
- **Idempotency & Verification:** `src/execution/` attaches a unique `idempotency_key` to every approved action and runs a post-execution verification check before marking the workflow complete.

---

## 5. Secrets & Configuration Security

- All secrets (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET`, `GEMINI_API_KEY`, `FINSIGHT_RAG_API_KEY`) are loaded via `pydantic-settings` from environment variables.
- Secrets are **never** hardcoded, committed to Git, returned in API error traces, or written to operational/audit logs.
- Separate credentials and environments for `development`, `staging`, and `production`.
