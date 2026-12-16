# Phase 10 — CI/CD and Release Strategy

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Scope:** Future GitHub Actions & Render promotion pipeline (No workflows created in Phase 10)

---

## 1. Branching & Pull Request Gates

- **Branches:** `main` (protected, staging auto-deploy after CI pass), short-lived `feat/*` / `fix/*` PR branches, and release tags (`vX.Y.Z`) for production promotion.
- **Mandatory PR Checks:**
  1. `ruff check src tests` (lint + security rules)
  2. `mypy src` (`strict = true`)
  3. `pytest -q` (full suite including `tests/security/`, `tests/phase8/`, `tests/phase9/`)
  4. Dependency vulnerability scan (`pip-audit`) and container build check (`docker build`)
  5. `git diff --check`

---

## 2. Staging, Approval Gates & Production Promotion

1. **Docker Build & Security:** Uses multi-stage `python:3.12-slim` `Dockerfile` running as non-root `appuser`; optional image vulnerability scan (Trivy) before push.
2. **Staging Deployment:** Merge to `main` triggers Render Staging deploy (Web + Worker) after forward-only Supabase staging migrations pass; automated smoke tests verify `/api/v1/health`, `/api/v1/ready`, auth rejection (`401`), and mock task lifecycle.
3. **Production Approval Gate:** Separate manual GitHub Environment / Render approval gate required before promoting the exact tested Docker digest to Production.
4. **Rollback:** Instant Render rollback to previous image digest; database migrations remain backward-compatible across N / N-1 app versions.
