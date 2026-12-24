# Phase 10 — Architecture and Deployment Plan (Master Overview)

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Baseline Commit:** `bd3b586b3707460a9d9032b0c49fda39a418dc93` (`Phase 9 complete - Security, Reliability and Performance Testing`)
**Phase Status:** Planning Only (No implementation, migrations, or deployment)

---

## 1. Current Implementation State Inventory

| Category | Components in Repository | Status |
|---|---|---|
| **Implemented & Tested** | FastAPI app (`src/main.py`), `/api/v1` routes (`health.py`, `tasks.py`, `actions.py`, `audit.py`), `CorrelationIdMiddleware`, `RateLimitMiddleware` (`src/api/rate_limit.py`), `SupabaseJWTVerifier`, `IdentityService`, `PermissionEngine`, `ApprovedToolGateway`, `NexusOrchestrator`, `FINN`/`SHERLOCK`/`ATLAS` engines, LangGraph `StateGraph` (`MemorySaver`), Phase 8 Decision/Planner/Policy/Approval/Execution/Verification engines, `BoundedActionLockRegistry`, `Dockerfile` | **352 pytest tests passing** |
| **Implemented (Mock-Tested Only)** | `SupabasePostgRESTRepository` & `SupabaseProfileStore` (`httpx.MockTransport`), `FINN`/`SHERLOCK`/`ATLAS` data providers (synthetic fixtures), `AllowlistedAdapterRegistry` / `MockActionAdapter` (`MOCK_ADAPTER`, `is_mock=True`) | **Verified via mocks only** |
| **Planned (Not Implemented)** | PostgreSQL `agent_system` repositories (`TaskRepository`, `ApprovalRepository`, `ExecutionRepository`, `VerificationRepository`, `AuditRepository`), LangGraph `AsyncPostgresSaver`, Redis distributed rate limiting/locks, Render background worker service, live Gemini & FinSight RAG HTTP clients, GitHub Actions CI/CD, `render.yaml` | **Designed in Phase 10** |
| **Requires Production Validation** | Live Supabase JWKS/RLS, Render Web + Worker + Redis scaling, `locust`/`k6` socket load testing, PITR backup/restore drills | **Pre-launch gates** |

---

## 2. Target Production Architecture Principles

1. **Four-Agent Architecture Preserved:** `NEXUS` remains the sole orchestrator; `FINN`, `SHERLOCK`, and `ATLAS` remain the only sub-agents and never invoke one another directly.
2. **Zero Security Regression:** `IdentityContext` is resolved server-side from verified Supabase JWTs + `public.profiles`; `PermissionEngine` and `ApprovedToolGateway` guard every agent and data tool call; Tier 3 restricted actions remain permanently prohibited; financial execution remains **mock-only** (`MOCK_ADAPTER`, `is_mock=True`) until a separately audited production-action phase is approved.
3. **Authoritative Persistence Split:** Supabase PostgreSQL (`agent_system` schema) is the authoritative durable store for tasks, checkpoints, proposals, approvals, executions, verification records, idempotency, and immutable audit logs. Redis provides ephemeral distributed rate limiting, short-lived locks, and job-queue signaling only.
4. **Independent Deployment:** Deployed on Render as an independent service pair (FastAPI Web Service + Background Worker Service) + Managed Redis, communicating with existing FinSight AI and FinSight RAG (`<FINSIGHT_RAG_SERVICE_URL>`) exclusively over authenticated HTTPS.
