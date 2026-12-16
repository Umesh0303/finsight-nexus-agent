# Phase 10 Deployment Readiness Report

**Assessment date:** 2026-12-14
**Decision:** **NOT READY — open M1 owner gates and deployment-readiness gaps**

## Executive finding

The local codebase contains an M1 PostgreSQL repository layer and its
transaction/fencing safeguards, but no evidence supports safely applying its
migration to the shared FinSight Supabase project. M2-M8 are incomplete or
lack required live/staging evidence. Passing offline checks are necessary but
not sufficient for deployment.

## Validation performed

- Ruff: passed on `src` and `tests`.
- Mypy: passed on 100 source files.
- Full suite: 419 passed, 3 live PostgreSQL cases skipped; one existing
  LangGraph pending-deprecation warning.
- Agent-specific tests: FINN 20 passed, SHERLOCK 9 passed, ATLAS 14 passed,
  NEXUS orchestration/API 13 passed.
- Loopback smoke test: Uvicorn started on `127.0.0.1` with `_env_file=None`
  and memory persistence; health, readiness, and OpenAPI returned HTTP 200;
  task route registration and unauthenticated 401 were verified; graceful
  lifespan shutdown passed. Readiness is configuration-derived, not live
  dependency health.
- The `.env` file was not directly opened or read. All test settings
  constructors and the module ASGI app use `_env_file=None`; database
  credentials and PostgreSQL target overrides were removed from the test
  process. An earlier test run may have parsed `.env`, but no values appeared
  in output.
- No external/shared database connection, Supabase Dashboard, Docker, Render,
  Redis, or external provider operation was performed. An offline negative
  test attempts only a non-listening loopback port and expects failure.
- `git diff --check` passed; an unopened psycopg pool was closed without
  opening a connection.
- Focused local security-hardening regressions: 109 passed. They cover
  mandatory JWT audience verification, task-owner revalidation and
  cancellation, repository ownership, approval visibility, and strict
  profile validation. No live Supabase or PostgreSQL request was made.

## High deployment-readiness findings

| ID | Finding | Evidence |
|---|---|---|
| HIGH-01 | Runtime database roles, grants, RLS, and profile RPC are not implemented or verified. | No M2 migration or live negative tests; persistence remains disabled by default. |
| HIGH-02 | Task processing and graph state are process-local and are not crash durable. | `src/api/v1/tasks.py` uses web-process `asyncio.create_task`; `src/orchestration/graph.py` defaults to `MemorySaver`. |
| HIGH-03 | Multi-worker coordination and rate limiting are not distributed. | Current rate limiter is in-memory; no Redis implementation or dependency exists. |
| HIGH-04 | Shared-project recovery and release gates are not evidenced. | Backup/restore/Storage-export execution was waived by the user for this task and remains unperformed; PostgREST evidence and fresh collision check are absent. |
| HIGH-05 | Customer-specific FINN/SHERLOCK work has no trusted server-side scope resolver or database RLS. | Non-admin requests now fail closed with `customer_scope_not_resolved` unless a trusted allowlist is supplied; the normal task API does not resolve that allowlist. No live provider/RLS test exists. |

The previously reproduced High DSN-target override has been remediated in
`src/data_access/test_safety.py`: effective psycopg options are parsed,
target-changing query/environment overrides are rejected, and same-target
comparison is independent of username. Destructive test cleanup and rollback
now remove known owned objects only and use `RESTRICT`. This local evidence
does not validate the actual shared database target; owner-confirmed canonical
target isolation remains necessary for non-Supabase DNS aliases.

A separate local application audit found that the permission engine previously
skipped customer membership validation when `scoped_customer_ids` was absent.
The engine now denies non-admin customer-scoped requests without a trusted
scope, and rejects business-scope access to individual balances and
transactions. These remediations are covered by regression tests. No live
customer data was accessed; the default providers use synthetic fixtures.
Until a trusted scope resolver and M2 RLS exist, customer-specific non-admin
work remains unavailable by design.

The final local hardening pass also requires configured JWT audience
verification, revalidates the task owner's user ID, role, account status, and
scope before background execution, enforces task ownership in repository
methods, applies requester/approver/admin and catalog-permitted same-scope
approval visibility, and fails closed on malformed or mismatched profile
records. These changes do not replace M2 database roles/RLS or live-provider
verification.

Additional M1 owner gates remain: explicit shared-project risk acknowledgement
and exact migration approval. M5-M8 also lack staging infrastructure,
integration/load/failover testing, PITR evidence, and external security
review. The readiness endpoint reports configuration-derived checks rather
than live dependency health.

## Recommendation

Do not deploy, migrate, enable PostgreSQL persistence, or begin
database-dependent M2 work. Preserve `persistence_backend="memory"`. The
user-directed waiver of backup/restore work is not risk acceptance; obtain
the project owner's M1 evidence and explicit authorization before
reassessing. M1 migration execution remains unauthorized and M2 remains
blocked. The owner-approval conditions are listed in
[`PHASE_10_OWNER_APPROVAL_GATE.md`](./PHASE_10_OWNER_APPROVAL_GATE.md).

Local development is ready only for memory/mock operation. Controlled
deployment and production remain not ready.

## Scope limitation

This report is a repository and offline-test assessment, not a full
penetration test, live Supabase audit, operational readiness certification,
or authorization to use production data. See
[`PHASE_10_FINAL_INDEPENDENT_AUDIT_REPORT.md`](./PHASE_10_FINAL_INDEPENDENT_AUDIT_REPORT.md)
for the domain-by-domain findings and audit limits.
