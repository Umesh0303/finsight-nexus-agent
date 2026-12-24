# Repository Cleanup Audit (`NEXUS agent`)

**Date:** 2026-12-24  
**Objective:** Clean, lightweight, production-oriented repository preserving all runtime, security, test, migration, and deployment functionality.

---

## 1. File Classification

1. **Essential Runtime Files (`src/`):**
   - `src/agents/` (`atlas`, `finn`, `nexus`, `sherlock`), `src/api/`, `src/approvals/`, `src/audit/`, `src/config/`, `src/data_access/`, `src/execution/`, `src/fraud_cases/`, `src/identity/`, `src/integrations/`, `src/memory/`, `src/orchestration/`, `src/permissions/`, `src/reporting/`, `src/schemas/`, `src/tools/`, `src/validation/`, `src/workflows/`, `src/main.py`, `src/worker.py`.
2. **Essential Test Files (`tests/`):**
   - All unit, security, RBAC, Phase 16–23 tests preserved intact.
3. **Essential Deployment & Configuration Files:**
   - `Dockerfile`, `pyproject.toml`, `.gitignore`, `.env.example`, `README.md`.
4. **Essential Database & Security Files:**
   - `migrations/0001`–`0008` and `rollback_0007`–`rollback_0008`
   - `phase20_supabase_preflight.sql`, `phase20_supabase_postflight.sql`
   - `scripts/phase22_live_postgres_rls_smoke.py`, `scripts/db/*`, `scripts/trace_sherlock.py`
   - Test-referenced Phase 16 SQL drafts kept in root (`PHASE16_RLS_MIGRATION_DRAFT.sql`, `PHASE16_RLS_ROLLBACK_DRAFT.sql`, `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql`, `PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql`).
5. **Active Documentation Kept in Root & `docs/`:**
   - Root: `README.md`, `PHASE19_FRONTEND_INTEGRATION_CONTRACTS.md`, `PHASE20_SUPABASE_MIGRATION_RUNBOOK.md`, `PHASE21_RUNTIME_DATABASE_AUDIT.md`, `PHASE21_1_ACTOR_CONTEXT_FIX_REPORT.md`, `PHASE22_LIVE_POSTGRES_RLS_VALIDATION.md`, `PHASE22_LIVE_POSTGRESQL_FINAL_REPORT.md`, `PHASE23_RENDER_POSTGRES_READINESS_AUDIT.md`, `REPOSITORY_CLEANUP_AUDIT.md`.
   - `docs/`: `AGENT_RESPONSIBILITY_MATRIX.md`, `DEPLOYMENT_GUIDE.md`, `MULTI_AGENT_WORKFLOW.md`, `SECURITY_AND_PERMISSION_ARCHITECTURE.md`.
6. **Historical Documentation (`docs/archive/`):**
   - Moved historical Phase 0–18 reports and earlier database/status markdown files from root and `docs/` into `docs/archive/` with original filenames preserved.
7. **Generated Files & Caches (Excluded via `.gitignore`):**
   - `.venv/`, `.mypy_cache/`, `.pytest_cache/`, `.ruff_cache/`, `__pycache__/`, `*.pyc`, `.vscode/`.
   - Removed generated build metadata `finsight_nexus_agent.egg-info/`.
8. **Source Code Inspection:**
   - `ruff check .` (0 issues) and `mypy src` (0 issues across 113 source files) confirm no dead imports or unreferenced/broken modules. All `src/` modules are preserved.

---

## 2. Environment & Secret Protection

- `git ls-files ".env*"` confirms **only `.env.example`** is tracked; `.env` is **not tracked** and is excluded by `.gitignore` (`.env`, `.env.*`, `!.env.example`).
- Local `.env` was never read, printed, or deleted.
- **Credential Rotation Recommendation:** Because a previously supplied project ZIP archive contained `.env`, **rotating all credentials contained in that `.env` file** (Supabase keys/JWT secret, database passwords, Gemini API key, RAG keys) is **strongly recommended** if that archive left your local machine.

---

## 3. Clean ZIP Distribution Plan

When creating a clean distributable archive of the repository, exclude:
- `.git/`
- `.venv/`
- `.env` and any `.env.*` (except `.env.example`)
- `.mypy_cache/`, `.pytest_cache/`, `.ruff_cache/`, `**/__pycache__/`, `*.pyc`, `*.pyo`, `*.egg-info/`, `build/`, `dist/`, `htmlcov/`, `.coverage`
- `.vscode/`, `.idea/`, `.DS_Store`, `Thumbs.db`
