# FinSight AI — Multi-Agent System (NEXUS)

Independent, security-first FastAPI backend service for the **FinSight AI** multi-agent system:
- **NEXUS** — Autonomous Orchestrator Agent
- **FINN** — Financial Intelligence Agent
- **SHERLOCK** — Fraud Detection & Investigation Agent
- **ATLAS** — Business Intelligence & Analytics Agent

> **Current Status:** Phase 1 (Project Foundation & FastAPI Backend Setup) complete. Agent implementations, authentication, and LangGraph orchestration are scheduled for Phases 2–8.

---

## Project Structure

```text
nexus-agent-service/
├── docs/                           # Phase 0 architecture & phase reports
├── src/
│   ├── api/                        # FastAPI routers, middleware, exception handlers
│   │   └── v1/                     # Versioned /api/v1 endpoints
│   ├── agents/                     # Agent packages (nexus, finn, sherlock, atlas)
│   ├── orchestration/              # LangGraph orchestration interfaces (Phase 3+)
│   ├── identity/                   # Supabase JWT & role resolution interfaces (Phase 2+)
│   ├── permissions/                # 10-step Permission & Identity Control Layer (Phase 2+)
│   ├── data_access/                # Parameterized RLS-preserving repositories (Phase 2+)
│   ├── integrations/               # Gemini LLM & FinSight RAG API clients (Phases 3, 11)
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

### 3. Configure Environment
```powershell
Copy-Item .env.example .env
```
Edit `.env` if needed for local overrides. Phase 1 runs without external Supabase or Gemini credentials.

### 4. Run the Service
```powershell
.venv\Scripts\uvicorn.exe src.main:app --reload --host 0.0.0.0 --port 8000
```

Endpoints:
- Liveness: `GET http://127.0.0.1:8000/api/v1/health`
- Readiness: `GET http://127.0.0.1:8000/api/v1/ready`
- Swagger UI (non-production): `http://127.0.0.1:8000/docs`

### 5. Run Tests & Quality Checks
```powershell
.venv\Scripts\pytest.exe -v
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\mypy.exe src
```
