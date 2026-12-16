# Phase 12 — NEXUS Live Integration Readiness Audit

**Overall Phase 12 Status:** **PARTIAL** (Local RBAC and offline architecture verified; live integrations **NOT VERIFIED** / **BLOCKED** on M1–M6 implementation and owner gates)
**Audit Mode:** Read-Only Codebase & Gate Inspection (Zero `.env` secrets exposed; zero live DB/infrastructure changes)

---

## 1. Executive Summary

NEXUS (`NEXUS`, `FINN`, `SHERLOCK`, `ATLAS`) has a **strong, locally verified RBAC and fail-closed core**:
- **Offline Verification:** `488 passed, 3 skipped` (`tests/security/test_phase11_rbac_remediation.py`: `8 passed`), Ruff (`All checks passed!`), Mypy (`100 source files`, 0 issues), `compileall`, and `git diff --check` all pass.
- **Live Readiness:** NEXUS is **not ready** for staging or production deployment. Several planned components (Redis coordination, durable LangGraph PostgreSQL checkpointing, Gemini SDK client, FinSight RAG HTTP client, standalone background worker, and Render multi-service config) exist only as interfaces, design docs, or in-memory/single-process implementations, and M1/M2 database prerequisites remain gated on owner actions.

---

## 2. Readiness Matrix by Integration Area

| Area | Status | Implemented Locally | Live / External Verification | Primary File Paths & Gaps |
|---|---|---|---|---|
| **A. Supabase Auth** | **PARTIAL** | `SupabaseJWTVerifier`, `IdentityService`, `SupabasePostgRESTRepository` | DNS/TLS/JWKS HTTP `200` verified; **live user JWT + `public.profiles` RLS NOT VERIFIED** | `src/identity/jwt_verifier.py`, `src/identity/resolver.py`, `src/data_access/supabase_repo.py`. Gap: customer-scope resolver & live Swagger/RLS test. |
| **B. PostgreSQL Persistence** | **PARTIAL / BLOCKED** | `PostgresDatabase`, `PostgresUnitOfWork`, 5 Postgres repos, `0001_milestone1_agent_system_core.sql` | **NOT VERIFIED** (3 live DB tests skipped; `NEXUS_TEST_DATABASE_URL` unset) | `src/data_access/db.py`, `src/data_access/postgres_repos.py`, `migrations/0001_milestone1_agent_system_core.sql`. Gap: M1 backup/migration gate, M2 least-privilege runtime role & RLS. |
| **C. Redis Coordination** | **NOT IMPLEMENTED** | `InMemoryRateLimiter` only; no `redis` package in `pyproject.toml` | **NOT VERIFIED** | `src/api/rate_limit.py`, `pyproject.toml`. Gap: distributed rate limiting (fail-closed on Redis outage), distributed locks/cancellation pubsub. |
| **D. LangGraph Checkpointing** | **PARTIAL** | `build_nexus_graph` with `MemorySaver()` | **NOT VERIFIED** | `src/orchestration/graph.py`, `src/orchestration/state.py`. Gap: `AsyncPostgresSaver`, `JsonPlusSerializer` allowlist, identity revalidation on resume. |
| **E. Gemini Integration** | **NOT IMPLEMENTED** | `LLMClient` protocol + deterministic fallback in `FinancialIntentClassifier` | **NOT VERIFIED** | `src/integrations/interfaces.py`, `src/agents/finn/classifier.py`. Gap: `google-genai` dependency, concrete `GeminiLLMClient`, timeouts/retries/redaction. |
| **F. FinSight RAG Integration** | **NOT IMPLEMENTED** | `FinSightRAGClient` protocol + `Settings` placeholders | **NOT VERIFIED** | `src/integrations/interfaces.py`, `src/config/settings.py`. Gap: HTTP client for `<FINSIGHT_RAG_SERVICE_URL>/api/v1/chat`, schemas, scope propagation. |
| **G. Background Worker** | **PARTIAL** | `claim_next_task`, `complete_task_with_fencing`, outbox methods in `PostgresTaskRepository` | **NOT VERIFIED** | `src/data_access/postgres_repos.py`, `src/api/v1/tasks.py`. Gap: standalone worker entrypoint; `tasks.py` still uses in-process `asyncio.create_task`; worker identity revalidation. |
| **H. Deployment Architecture** | **PARTIAL / BLOCKED** | Web-only `Dockerfile` (`uvicorn src.main:app`) | **NOT VERIFIED** | `Dockerfile`, `pyproject.toml`. Gap: `render.yaml`, worker service definition, Redis provisioning, monitoring/health probes for downstream dependencies. |

---

## 3. Critical & High Security Findings for Live Integration

1. **[HIGH — Design Gap for M4] Stale Identity in LangGraph Checkpoint Resume:**
   - `NexusGraphState` (`src/orchestration/state.py`) stores `identity: IdentityContext`. When `AsyncPostgresSaver` replaces `MemorySaver()` in M4, resuming a checkpointed graph could reuse a stale `identity` snapshot if role/scope/status changed while paused.
   - **Required Control:** Revalidate current role, scope, and `account_status` from `IdentityService` / M2 `read_user_profile_status` before resuming any node.
2. **[HIGH — M2 Prerequisite] Runtime Database Role & RLS:**
   - `migrations/0001_milestone1_agent_system_core.sql` is unapplied and no least-privilege application runtime role exists yet. The privileged `postgres` account must **never** be used as the runtime application role.
3. **[HIGH — M3 Prerequisite] Single-Process Rate Limiter & Fail-Closed Outage Behavior:**
   - `src/api/rate_limit.py` (`InMemoryRateLimiter`) does not synchronize across workers and cannot enforce fail-closed distributed rate limits during Redis outages.
4. **[MEDIUM — M2/RLS] Customer-Scope Resolution:**
   - Non-admin customer-scoped requests fail closed unless a trusted server-resolved customer scope is supplied (`src/permissions/controller.py`), and no live customer-assignment resolver exists yet.

---

## 4. Known Limitations & Unverified Items

- **Live Supabase JWT + `public.profiles` RLS:** Not yet verified end-to-end with a genuine user token in Swagger (`/docs`).
- **Live PostgreSQL Integration:** 3 tests in `tests/phase10/test_milestone1_postgres_persistence.py` skipped (`NEXUS_TEST_DATABASE_URL` unset).
- **External Services:** Redis, Gemini API, FinSight RAG API, and Render staging/production are unverified.
