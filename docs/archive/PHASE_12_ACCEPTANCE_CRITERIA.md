# Phase 12 — Measurable Acceptance Criteria for Live Integration

Every milestone below must pass all listed criteria before promotion to the next stage.

---

## A. Supabase Authentication
- Genuine Supabase `ES256`/`RS256` JWT passes signature, `iss`, `aud`, `exp`, and `sub` validation via JWKS.
- `public.profiles` lookup via user JWT succeeds under RLS and returns canonical `role` (`admin`, `business_analyst`, `risk_analyst`, `customer`, `unassigned`) and `account_status`.
- Role downgrade or `account_status != 'active'` immediately denies subsequent API calls and in-flight/queued background tasks.

## B. PostgreSQL Persistence (M1 & M2)
- All 3 live PostgreSQL tests in `tests/phase10/test_milestone1_postgres_persistence.py` pass against an isolated `agent_system_test*` target.
- Application runtime connects as a least-privilege non-`postgres` role; `SELECT current_user` is not `postgres`.
- `agent_system.audit_logs` rejects `UPDATE` and `DELETE` via `trg_audit_logs_append_only`.
- Fencing tokens reject stale worker writes (`StaleFencingTokenError`).

## C. Redis Coordination (M3)
- Distributed rate limiting enforces limits consistently across `>= 2` API worker processes.
- Protected routes (`/api/v1/agent/*`, `/api/v1/audit/*`) fail closed (`503`) when Redis is unreachable (never silently bypassing rate limits).

## D. LangGraph Checkpointing & Worker (M4)
- Standalone worker claims tasks via `FOR UPDATE OF s SKIP LOCKED` with monotonic fencing tokens.
- Crash/restart test demonstrates a lease-expired task is reclaimed without duplicate execution.
- Resuming a checkpointed graph revalidates current user role, scope, and `account_status` before executing any node; downgraded/suspended users are rejected (`TaskStatus.REJECTED`).

## E. Gemini Integration (M6)
- `GeminiLLMClient` enforces explicit timeout, bounded retries, Pydantic schema validation, and log redaction (zero secrets/PII in logs).
- FINN financial metrics remain 100% deterministic (`Decimal`); LLM failures fall back safely or fail closed without inventing numbers.

## F. FinSight RAG Integration (M6)
- Client authenticates to `<FINSIGHT_RAG_SERVICE_URL>/api/v1/chat` with both service credentials and user-scoped authorization/customer context.
- Cross-customer retrieval attempts are denied; responses validate against strict Pydantic schemas with provenance references.

## G. Deployment & Quality Gates (M5, M7, M8)
- `pytest` (offline + isolated DB), `ruff check src tests`, `mypy src`, `python -m compileall -q src tests`, and `git diff --check` all exit `0`.
- Staging health/readiness, auth rotation, Redis outage, and worker recovery drills pass with zero Critical/High findings.
