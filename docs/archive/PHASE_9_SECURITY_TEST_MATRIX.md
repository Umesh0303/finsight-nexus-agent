# Phase 9 — Security Test Matrix

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System  
**Scope:** Authentication, Authorization, Data Protection, Prompt/Output Security, and Approval/Execution Invariants

---

## 1. Authentication, Identity & Role Escalation Matrix

| ID | Threat / Scenario | Target Modules | Expected Behavior |
|---|---|---|---|
| SEC-01 | Expired, invalid signature, wrong `iss`, wrong `aud`, or `alg=none` JWT | `src/identity/jwt_verifier.py` | Fail closed with `401 AuthenticationError`; no identity resolved |
| SEC-02 | Missing user profile, inactive/suspended `account_status`, or `unassigned` role | `src/identity/resolver.py`, `src/data_access/supabase_repo.py` | Fail closed (`401`/`403`); customer/unassigned denied agent access |
| SEC-03 | Client-supplied role/scope/user_id override in body or headers | `src/api/dependencies.py`, `src/api/v1/tasks.py`, `src/api/v1/actions.py` | Ignored; canonical DB profile + `IdentityContext` remain authoritative |
| SEC-04 | Role escalation (`customer` -> `risk_analyst`, `business_analyst` -> `admin`) | `src/permissions/controller.py`, `src/permissions/policies.py` | Denied (`403 AuthorizationError`) and audited (`DENY`) |

## 2. Agent Routing, Data Scope & PII Protection Matrix

| ID | Threat / Scenario | Target Modules | Expected Behavior |
|---|---|---|---|
| SEC-05 | Unauthorized agent invocation (`business_analyst` -> `sherlock`, `risk_analyst` -> `atlas`) | `src/agents/nexus/router.py`, `src/permissions/controller.py` | Blocked before execution; audit event recorded |
| SEC-06 | Sub-agent direct invocation / PermissionEngine bypass attempt | `src/tools/gateway.py`, `src/agents/nexus/orchestrator.py` | Rejected; NEXUS remains sole orchestrator and all data flows through `ApprovedToolGateway` |
| SEC-07 | Cross-customer / cross-account data access outside authorized scope | `src/data_access/`, `src/permissions/controller.py` | Denied or filtered to authorized customer scope |
| SEC-08 | Field-level projection & PII masking bypass | `src/permissions/controller.py` (`project_and_mask_records`) | Restricted fields stripped; masked fields retain `****` masking |
| SEC-09 | Secret, JWT, or credential leakage in logs or audit metadata | `src/audit/models.py` (`sanitize_audit_metadata`), `src/config/logging.py` | Sensitive keys redacted; `SecretStr` never serialized |

## 3. Prompt Injection, Output Validation & API Input Matrix

| ID | Threat / Scenario | Target Modules | Expected Behavior |
|---|---|---|---|
| SEC-10 | Prompt injection in user query or agent textual outputs (`limitations`, `summary`, string metrics) | `src/validation/validator.py`, `src/agents/nexus/decision_engine.py` | Malicious instruction patterns flagged/rejected; LLM text cannot authorize actions |
| SEC-11 | Untrusted agent output, fabricated evidence, or missing `is_mock` provenance | `src/validation/normalizer.py`, `src/validation/validator.py`, `src/validation/aggregator.py` | Invalid attribution or missing provenance rejected fail-closed |
| SEC-12 | Oversized payloads, invalid UUIDs, extra JSON fields (`extra="forbid"`), malformed headers | `src/api/v1/tasks.py`, `src/api/v1/actions.py`, `src/agents/nexus/action_planner.py` | Rejected with `422` / `400`; no unhandled `500` |
| SEC-13 | Rate limiting / burst abuse against `/tasks` and `/actions` | `src/api/middleware.py`, `src/api/v1/` | Documented current gap (no HTTP rate-limiter yet); verify graceful handling and plan middleware if required |

## 4. Approval & Controlled Execution Security Matrix

| ID | Threat / Scenario | Target Modules | Expected Behavior |
|---|---|---|---|
| SEC-14 | Self-approval of Tier 1 or Tier 2 action | `src/approvals/engine.py`, `src/execution/engine.py` | Rejected (`403 self_approval_prohibited`) and audited |
| SEC-15 | Unauthorized approver role or cross-scope approver | `src/approvals/engine.py`, `src/approvals/risk_policy_evaluator.py` | Rejected (`403`) and audited |
| SEC-16 | Approval expiration (4h / 12h / 24h TTLs) & replay of decided approval | `src/approvals/engine.py`, `src/execution/engine.py` | Rejected (`410 approval_expired`, `409 approval_already_decided`) |
| SEC-17 | Canonical SHA-256 payload-hash tampering & idempotency conflicts | `src/approvals/schemas.py`, `src/approvals/engine.py`, `src/execution/engine.py` | Rejected (`409 payload_hash_mismatch` / `idempotency_conflict`) |
| SEC-18 | Requester identity mismatch or permission revocation between approval and execution | `src/execution/engine.py`, `src/api/v1/actions.py` | Execution blocked (`403`) prior to adapter call |
| SEC-19 | Verification persistence failure or audit sink failure | `src/execution/engine.py`, `src/execution/verifier.py`, `src/approvals/engine.py` | Verification failure -> `ExecutionStatus.FAILED`; audit denial failure never masks security denial |
| SEC-20 | Tier 3 action injection (even with fabricated approval) or `PRODUCTION_ADAPTER` attempt | `src/approvals/catalog.py`, `src/approvals/schemas.py`, `src/execution/engine.py` | Permanently rejected across all layers |
