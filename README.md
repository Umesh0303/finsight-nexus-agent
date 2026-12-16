# FinSight AI — Multi-Agent System (NEXUS)

Independent, security-first FastAPI backend service for the **FinSight AI** multi-agent system:
- **NEXUS** — Autonomous Orchestrator Agent
- **FINN** — Financial Intelligence Agent
- **SHERLOCK** — Fraud Detection & Investigation Agent
- **ATLAS** — Business Intelligence & Analytics Agent

> **Current Status:** The local service, NEXUS orchestration, and the FINN, SHERLOCK, and ATLAS agents are implemented with deterministic analysis and synthetic fixtures. PostgreSQL persistence, distributed workers/checkpoints, live financial-data providers, and concrete Gemini/RAG clients are not production-ready. Keep persistence on `memory`; the M1 migration is unauthorized, database-dependent M2 is blocked, and deployment is not approved.

---

## Project Structure

```text
nexus-agent-service/
├── docs/                           # Phase 0 architecture & phase reports
├── src/
│   ├── api/                        # FastAPI routers, middleware, exception handlers
│   │   └── v1/                     # Versioned /api/v1 endpoints
│   ├── agents/                     # Agent packages (nexus, finn, sherlock, atlas)
│   ├── orchestration/              # LangGraph orchestration and in-memory checkpoints
│   ├── identity/                   # Supabase JWT verification and server-side role resolution
│   ├── permissions/                # Central role, tool, field, and customer-scope controls
│   ├── data_access/                # Memory repositories and guarded PostgREST/PostgreSQL adapters
│   ├── integrations/               # Typed integration interfaces; live Gemini/RAG clients pending
│   ├── tools/                      # Schema-bound agent tools (no arbitrary SQL)
│   ├── workflows/                  # Workflow policies & templates
│   ├── approvals/                  # HITL approval queue & policy gates (Phase 8)
│   ├── execution/                  # Idempotent action execution & verification (Phase 8)
│   ├── validation/                 # Output sufficiency & conflict detection (Phase 7)
│   ├── memory/                     # Durable checkpoint adapters (Phase 3+)
│   ├── audit/                      # Immutable audit logging (Phase 2+)
│   ├── reporting/                  # Management & investigation formatters (Phase 6+)
│   ├── schemas/                    # Pydantic v2 models & task lifecycle contracts
│   └── config/                     # Settings validation & structured JSON logging
├── tests/                          # Automated pytest suite
├── .env.example                    # Environment variable template (placeholders only)
├── .gitignore
├── Dockerfile
└── pyproject.toml
```

---

## Local Setup

### 1. Prerequisites
- Python 3.12+ (tested on 3.13)
- `uv` (recommended) or `pip`

### 2. Create Virtual Environment & Install Dependencies
```powershell
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```

### 3. Configure Environment & Local JWT Authentication

No `.env` file is needed for unauthenticated `/api/v1/health` and `/api/v1/ready` checks.
`Settings` loads configuration from `.env` (gitignored) and process environment variables.

To authenticate a real Supabase user in Swagger (`http://127.0.0.1:8000/docs`), set these variables in your local `.env` (never commit `.env` or use the `service_role` key as a user token):

- `SUPABASE_JWT_AUDIENCE="authenticated"` (required; Supabase user access tokens carry `aud="authenticated"`)
- `SUPABASE_URL="https://<YOUR_PROJECT_REF>.supabase.co"` (derives `SUPABASE_JWT_ISSUER` and `SUPABASE_JWKS_URL` automatically)
- `SUPABASE_ANON_KEY="<YOUR_SUPABASE_ANON_KEY>"` (used by `SupabasePostgRESTRepository` to query `public.profiles` under the caller's RLS)
- `SUPABASE_JWT_SECRET="<YOUR_SUPABASE_JWT_SECRET>"` *(optional; required only if your project signs tokens with `HS256` instead of `ES256`/`RS256` JWKS)*

In Swagger UI (`/docs`), click **Authorize**, paste a valid Supabase user `access_token` (for an `active` user in `public.profiles` with role `admin`, `risk_analyst`, or `business_analyst`), and execute `POST /api/v1/agent/tasks`.

### 4. Run the Service Locally
```powershell
$env:PERSISTENCE_BACKEND = "memory"
.venv\Scripts\uvicorn.exe src.main:app --host 127.0.0.1 --port 8000
```

Keep the local server bound to loopback. `PERSISTENCE_BACKEND=memory` is the
safe default; do not enable PostgreSQL persistence until the M1 owner gates
and subsequent database security work are approved and verified.

Endpoints:
- Liveness: `GET http://127.0.0.1:8000/api/v1/health`
- Readiness: `GET http://127.0.0.1:8000/api/v1/ready`
- Swagger UI (non-production): `http://127.0.0.1:8000/docs`

Readiness reports whether integration settings are populated; it does not
perform a live health check of Supabase, Gemini, or FinSight RAG. FINN and
SHERLOCK use synthetic fixtures by default. Non-admin customer-specific data
requests fail closed unless a trusted server-side customer scope is resolved;
business scope does not permit individual account-balance or transaction
records. The local service is not production-ready.

### 5. Run Tests & Quality Checks
```powershell
.venv\Scripts\pytest.exe -v
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\mypy.exe src
```
