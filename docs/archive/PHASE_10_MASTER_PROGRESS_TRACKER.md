# Phase 10 Master Progress Tracker

**Updated:** 2026-12-14
**Overall status:** **NOT READY FOR CONTROLLED DEPLOYMENT**

Statuses describe evidence in this repository and the historical M1 evidence
documents. No status implies permission to change the database or infrastructure.

| Milestone | Status | Completed evidence | Open exit conditions |
|---|---|---|---|
| M1 - PostgreSQL repositories | **LOCAL CODE REVIEW VERIFIED / OWNER GATE BLOCKED** | DSN-target override remediation, dedicated-schema-only test cleanup, rollback `RESTRICT`, dotenv-safe tests, pool startup cleanup; current Ruff/Mypy and full offline suite (419 passed) pass. Three live-DB tests skipped. | Backup/restore/Storage export were waived for this task and remain unperformed; archive/hash verification, isolated restore, manual PostgREST evidence, fresh read-only collision check, review, and explicit owner approval remain open. Do not execute migration before these gates. |
| M2 - Supabase RLS, roles and profile RPC | **BLOCKED** | Design documents only. | M1 gate completion and explicit approval; least-privilege roles/RLS/profile RPC implementation and isolated/staging negative tests. No shared DB work authorized here. |
| M3 - Redis coordination | **BLOCKED** | In-process limiter exists. | M2/architecture decisions; approved Redis provider and cost; implementation, distributed concurrency and outage tests. |
| M4 - Worker and durable graph | **BLOCKED** | Current web process task dispatch and in-memory graph checkpoint identified. | M2/M3 prerequisites; worker, durable checkpoint, serialization allowlist, identity revalidation, crash/reclaim tests. |
| M5 - Render infrastructure | **BLOCKED** | Web-only Dockerfile. | Owner approval, provider pricing/limits and secret/network plan; staging IaC and container validation. |
| M6 - FinSight/RAG integration | **BLOCKED** | Protocol/configuration placeholders. | Verified API contract/auth/schema, data scope, security review, typed clients and contract tests. |
| M7 - Staging deployment | **BLOCKED / NOT STARTED** | No deployment evidence. | M1-M6 exit evidence and explicit staging authorization. |
| M8 - Staging validation | **BLOCKED / NOT STARTED** | No staging test evidence. | M7; load, failover, auth rotation, recovery/PITR exercises and findings remediation. |
| M9 - Production readiness | **NOT READY** | Offline static and Phase 10 test results only. | Signed M1-M8 gates, operational monitoring/DR evidence, risk decisions, and explicit production approval. |

## Verification run

- `ruff check src tests`: passed.
- `mypy src`: passed (100 source files).
- `pytest -q tests\phase10`: earlier focused run, 51 passed, 3 skipped (live PostgreSQL tests).
- `git diff --check`: passed.
- The skipped tests are live PostgreSQL integration coverage; the test URL
  was explicitly removed from the test subprocess environment.
- Final full offline suite: **419 passed, 3 skipped**, with one existing
  LangGraph pending-deprecation warning. Database target variables were
  removed from the test process; the three skips are live PostgreSQL tests.
  Final focused security-hardening regressions: **109 passed**, with the same
  warning. No `.env` file or secret value was read.
- Agent-specific results: FINN 20 passed, SHERLOCK 9 passed, ATLAS 14 passed,
  NEXUS orchestration/API 13 passed. Ruff passed; Mypy passed for 100 source
  files. Test-source AST verification found no implicit dotenv-loading
  `Settings` constructor or zero-argument `create_app()` call.
- A loopback Uvicorn smoke test used `_env_file=None` and memory persistence;
  health/readiness/OpenAPI returned HTTP 200, the task route was registered,
  unauthenticated task submission returned HTTP 401, and graceful lifespan
  shutdown passed. Readiness reports configuration, not downstream reachability.
- Local security hardening now requires JWT audience verification, task-owner
  identity revalidation before execution, repository-level task ownership,
  consistent approval visibility rules, and strict Supabase profile
  validation. These are offline code checks only; live providers and database
  behavior remain unverified.
- The M1 safety fix requires the dedicated `agent_system_test` namespace
  (optionally suffixed), uses effective psycopg DSN parsing, rejects
  target-changing query/environment overrides, and compares host/port/database
  independent of username. Destructive fixture cleanup and rollback drop only
  known owned objects and use `RESTRICT`, never `CASCADE`. App dependencies
  reuse the explicit dotenv-free settings object. It does not enable live
  integration tests; approved non-Supabase DNS aliases still require
  owner-confirmed target isolation.
- A separate local authorization review found and remediated a High
  customer-scope gap: non-admin customer-scoped requests now fail closed
  unless a trusted server-resolved scope is supplied, and requested IDs are
  checked against it. Business scope no longer permits individual balance or
  transaction records. The API has no trusted scope resolver yet; this
  remains a local functionality and M2/RLS dependency, not permission to
  trust a client-supplied ID.

## Release controls

- `PERSISTENCE_BACKEND=memory` remains the source default; no persistent
  environment configuration was changed.
- No migration or rollback executed.
- No backup or restore executed.
- No remote infrastructure created or modified.
- No deployment performed.
- Backup, restore, and Storage-export execution were waived by the user for
  this task and were not performed. This is not risk acceptance. Backup/hash,
  isolated restore, Storage objects, Dashboard, and fresh collision evidence
  remain unverified; the M1 gate remains blocked.
- M1 migration execution is unauthorized. Database-dependent M2 remains
  blocked until the project owner supplies the required evidence and approval.
- M1-M9 audit records: `PHASE_10_M1_AUDIT_RECORD.md` through
  `PHASE_10_M9_AUDIT_RECORD.md`.
- Final independent audit: `PHASE_10_FINAL_INDEPENDENT_AUDIT_REPORT.md`.
- Local audit/readiness and cleanup records:
  `LOCAL_COMPLETION_AUDIT.md`, `NEXUS_LOCAL_READINESS_REPORT.md`, and
  `REPOSITORY_CLEANUP_REPORT.md`.
- Decision and approvals: [`PHASE_10_OWNER_APPROVAL_GATE.md`](./PHASE_10_OWNER_APPROVAL_GATE.md).
