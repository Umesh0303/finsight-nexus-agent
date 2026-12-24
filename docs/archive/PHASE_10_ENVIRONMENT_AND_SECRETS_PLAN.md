# Phase 10 — Environment and Secrets Management Plan

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Environments:** `development` (local), `test` (CI/pytest), `staging` (Render), `production` (Render)

---

## 1. Environment Variable Matrix (Aligned with `src/config/settings.py` & `.env.example`)

| Variable | Purpose | Required Scope | Secret? | Storage Location |
|---|---|---|---|---|
| `ENVIRONMENT` | `development` / `staging` / `production` | All | No | Render Env / `.env` |
| `DEBUG`, `LOG_LEVEL`, `LOG_JSON` | Logging & FastAPI debug (`debug=false` enforced in prod) | All | No | Render Env |
| `CORS_ALLOWED_ORIGINS`, `CORS_ALLOW_CREDENTIALS` | Explicit frontend origins (no `*` with credentials in staging/prod) | All | No | Render Env |
| `PERSISTENCE_BACKEND` *(new)* | `"memory"` (dev/test) or `"postgres"` (staging/prod) | All | No | Render Env |
| `SUPABASE_URL`, `SUPABASE_JWT_AUDIENCE`, `SUPABASE_JWT_ISSUER`, `SUPABASE_JWKS_URL` | Supabase Auth & JWKS verification | Staging, Prod | No | Render Env |
| `SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET` | PostgREST anon key & optional HS256 secret | Staging, Prod | **Yes** | Render Secret Env Group |
| `DATABASE_URL`, `AGENT_DB_SCHEMA` | Shared FinSight Supabase Transaction Pooler DSN (`port 6543`) & `agent_system` schema (`prepare_threshold=None`) | Staging, Prod | **Yes (DSN)** | Render Secret Env Group / local `.env` |
| `NEXUS_TEST_DATABASE_URL`, `NEXUS_TEST_SCHEMA` | Strictly isolated test DB DSN (`agent_system_test`) — **never** the shared FinSight DB | Test / CI only | **Yes (DSN)** | CI / local test shell only |
| `REDIS_URL` *(new)* | `rediss://...` connection string for rate limiting & locks | Staging, Prod | **Yes** | Render Secret Env Group |
| `GEMINI_API_KEY`, `GEMINI_FLASH_MODEL`, `GEMINI_PRO_MODEL` | Google Gemini LLM access | Staging, Prod | **Yes (Key)** | Render Secret Env Group |
| `FINSIGHT_RAG_API_URL`, `FINSIGHT_RAG_API_KEY` | FinSight RAG HTTP integration | Staging, Prod | **Yes (Key)** | Render Secret Env Group |
| `FINSIGHT_CORE_API_URL`, `FINSIGHT_CORE_API_KEY` | FinSight Core HTTP integration | Staging, Prod | **Yes (Key)** | Render Secret Env Group |
| `RATE_LIMIT_ENABLED`, `RATE_LIMIT_WINDOW_SECONDS`, `RATE_LIMIT_AUTH_REQUESTS`, `RATE_LIMIT_EXPENSIVE_REQUESTS`, `RATE_LIMIT_UNAUTHENTICATED_REQUESTS`, `RATE_LIMIT_TRUSTED_PROXIES` | Rate-limiter thresholds & Render proxy allowlist | All | No | Render Env |
| `WORKER_CONCURRENCY`, `WORKER_SHUTDOWN_GRACE_SECONDS`, `EXTERNAL_HTTP_TIMEOUT_SECONDS` *(new)* | Worker pool, graceful drain & HTTP timeouts | Staging, Prod | No | Render Env |

---

## 2. Rotation & Emergency Revocation

- **JWKS Keys:** Automatic rotation via Supabase JWKS cache (`SUPABASE_JWKS_CACHE_TTL_SECONDS=300`).
- **API Keys / DB Passwords / Redis Auth:** Stored exclusively in Render Secret Environment Groups (never in Git or Docker images), rotated every 90 days via dual-key overlap where supported, and immediately revocable via Render secret update + zero-downtime service restart.
