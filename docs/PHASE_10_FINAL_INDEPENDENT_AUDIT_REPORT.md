# Phase 10 Final Independent Audit Report

**Assessment date:** 2026-12-14
**Decision:** **NOT READY — M1 owner gates and deployment-readiness gaps remain**

## Executive summary

The current repository is not ready for controlled staging or production
deployment. Independent review reproduced a High DSN-target validation
bypass, then verified the local remediation and regression cases. A later
local application review found that non-admin customer-scoped requests could
omit their trusted customer allowlist; the permission engine now fails closed
until a server-resolved scope is supplied. Business-scope access to individual
account and transaction records was also removed. Additional PostgREST
response/query validation and mock-data provenance handling were hardened.
No unresolved High code vulnerability was confirmed in the reviewed local
paths. High readiness gaps remain: database RLS/roles and a trusted customer
scope resolver are not implemented or externally verified, task/checkpoint
processing is not durable, distributed coordination is absent, and
shared-project backup/restore gates are incomplete.

The final local hardening pass additionally closed five identity and
authorization gaps: JWT audience is mandatory, background tasks revalidate
owner identity/status/scope before execution, task repositories enforce
ownership, approval visibility is role/scope constrained, and Supabase
profile records are validated against the token subject. These changes are
covered by offline regression tests only.

The report does not authorize a migration, use of PostgreSQL persistence,
infrastructure creation, or deployment.

## Audit scope and evidence boundary

Reviewed current repository state, existing Phase 10 design and gate
documents, M1 migration/repository/test-safety code, relevant authentication,
permission, tool-gateway, task, graph, rate-limit, logging, health, Docker,
and integration modules. Existing uncommitted changes were preserved.

The independent M1 review examined the database layer, migration, rollback,
safety guards, application wiring, and tests. It reproduced a High
connection-target override in the destructive-test DSN validator. The
validator, cleanup boundaries, dotenv behavior, rollback procedure, and pool
lifecycle were remediated and rechecked against their call paths. M2-M9 are
not independently certified for production: required implementations,
isolated database tests, staging evidence, or owner approvals are absent.

No `.env` file was directly opened, printed, or extracted. A prior Phase 10
test run may have implicitly parsed `.env`; no values appeared in output.
All test settings constructors and the module ASGI app now use
`_env_file=None`; the full suite was run with database and connection-override
environment variables removed from the test process. No external/shared
database connection, migration, backup, restore, dashboard change,
infrastructure operation, or deployment was performed during this
assessment. Backup, restore, and Storage-export operations were waived by the
user for this task and remain unperformed; this is not risk acceptance. An
offline negative-path test attempts the non-listening loopback address
`127.0.0.1:59999` and asserts connection failure.

## Findings

| ID | Severity | File / lines | Finding and evidence | Status / remaining risk |
|---|---|---|---|---|
| HIGH-01 | 🟠 HIGH | `src/data_access/test_safety.py:32-47,131-183,220-243` | A historical validator accepted libpq target-changing URI options and compared targets including username; runtime reproduction showed query overrides could redirect the effective host/database. | **RESOLVED locally.** Effective psycopg target is parsed; target query/environment overrides are rejected; target equality ignores user and normalizes loopback aliases. Tests cover each. Non-Supabase DNS aliases still require owner-confirmed canonical target isolation. |
| HIGH-02 | 🟠 HIGH | `migrations/0001_milestone1_agent_system_core.sql:199-220` | Runtime DB roles/RLS and a scoped profile RPC are not implemented or verified; application checks alone are not database isolation. | **OPEN readiness gate.** Migration revokes PUBLIC/anon/authenticated access; do not enable persistence until the M2 DB security model is implemented and externally verified. |
| HIGH-03 | 🟠 HIGH | `docs/PHASE_10_OWNER_APPROVAL_GATE.md:16-33` | Full shared-database backup, archive/checksum validation, isolated restore, Storage object export, PostgREST evidence, fresh collision check, and explicit owner approval are absent. | **BLOCKED.** The user waived backup/restore/Storage execution for this task; no evidence exists and the shared-project recovery risk is not accepted. Owner action and separate authorization remain required. |
| HIGH-04 | 🟠 HIGH | `src/api/v1/tasks.py:192`; `src/orchestration/graph.py:134` | Web-process task dispatch and in-memory graph checkpoints do not provide durable task execution or checkpoint recovery across restarts. | **OPEN architecture gate.** Blocks reliable worker deployment; no M4 work is authorized before M1 approval. |
| HIGH-05 | 🟠 HIGH | `src/api/rate_limit.py:39-53,96-131` | Rate limiting and coordination remain process-local; no distributed Redis-backed controls are implemented. | **OPEN architecture gate.** Blocks multi-worker operation. |
| HIGH-06 | 🟠 HIGH | `src/permissions/controller.py:189-200`; `src/api/v1/tasks.py:171-198`; `src/agents/nexus/planner.py:68-73` | Before remediation, a non-admin task could supply a customer ID without a trusted case/customer allowlist; the membership check was skipped when `scoped_customer_ids` was absent. The reviewed default providers are synthetic, so no live-data disclosure was demonstrated. | **RESOLVED locally.** Non-admin customer-scoped requests now fail with `customer_scope_not_resolved` unless a trusted server scope is supplied; membership is checked when present. No scope resolver exists yet, so those requests remain unavailable until one and database RLS are implemented and verified. |
| MED-01 | 🟡 MEDIUM | `tests/phase10/test_milestone1_postgres_persistence.py:123-142`; `scripts/db/rollback_agent_system.sql:15-26` | Previous cleanup/rollback used schema `CASCADE`, which could remove dependent objects outside the target schema. | **RESOLVED locally.** Known owned objects are dropped in dependency order and schema removal uses `RESTRICT`; external dependencies/unknown objects fail closed. Neither script was executed. |
| MED-02 | 🟡 MEDIUM | `src/main.py:68,103`; test settings constructors | Import-time ASGI app creation and test settings could implicitly load `.env` during tests. | **RESOLVED locally.** ASGI module app and all test settings constructors use `_env_file=None`; the full test suite passed with database credentials and connection overrides removed from the test process. No `.env` file was read. |
| MED-03 | 🟡 MEDIUM | `src/permissions/policies.py:89-150` | Business scope previously allowed per-customer account balances and transaction histories, contrary to the documented aggregate/anonymized-data boundary. | **RESOLVED locally.** Business field policies were removed for those individual-data tools. An approved aggregate FINN source remains missing. |
| LOW-02 | ⚪ LOW | `src/data_access/supabase_repo.py:78-143` | Generic filter parameters could override repository `select`/`limit`, and malformed/non-list responses were converted to an empty result. The only reviewed call site uses a fixed profile-ID filter; no untrusted bypass was verified. | **RESOLVED locally.** Reserved filter names are rejected and malformed response shapes raise an explicit error. No live PostgREST request was made. |
| LOW-03 | ⚪ LOW | `src/validation/aggregator.py:182` | Empty/failed results previously set `contains_mock_data=True` despite having no successful output. | **RESOLVED locally.** The flag now reflects validated outputs only. |
| LOW-01 | ⚪ LOW | `src/main.py:35-48`; `tests/phase10/test_db_pool_safeguards.py:123-132` | Pool open failure could bypass lifecycle cleanup. | **RESOLVED locally.** Shutdown is protected by `finally`; focused fake-pool test and no-connect unopened-pool check passed. |
| HIGH-07 | 🟠 HIGH | `src/api/v1/tasks.py:76-117`; `tests/nexus/test_nexus_api.py:150-220` | A queued task could previously use submission-time identity. **Precondition:** the owner's role, status, or scope is revoked/changed after submission but before background execution. | **RESOLVED locally.** Identity is re-resolved immediately before execution and user, role, normalized account status, and scope must match. A conditional `QUEUED` claim blocks cancelled/stale tasks. Any future durable worker must repeat this verification. |
| MED-04 | 🟡 MEDIUM | `src/config/settings.py:98-111`; `src/identity/jwt_verifier.py:71-127`; `tests/security/test_auth_jwt.py:62-73,108-115` | An omitted JWT audience could previously disable audience checking. **Precondition:** authentication is configured without an expected audience and an otherwise valid token has a different audience. | **RESOLVED locally.** Missing/malformed configured audience fails closed and token audience validation is mandatory. Live deployed issuer/audience values remain unverified. |
| MED-05 | 🟡 MEDIUM | `src/approvals/engine.py:111-142,604-660`; `tests/phase8/test_step5_approval_engine.py:160-222` | Approval inspection needed consistent requester, approver, active-role, and same-scope reviewer rules. **Precondition:** a same-scope caller knows an action ID but is not permitted by the action catalog, or attempts to inspect a decided request without being requester/decider/admin. | **RESOLVED locally.** Pending visibility is restricted to requester/admin/catalog-permitted same-scope reviewers; after decision, requester/recorded approver/admin only. Cross-user and cross-role tests pass. |
| MED-06 | 🟡 MEDIUM | `src/memory/task_store.py:62-78,125-158`; `src/data_access/postgres_repos.py:211-293`; `tests/security/test_repository_ownership.py` | Task ownership checks previously depended on HTTP routes. **Precondition:** a future service/internal caller bypasses the route-level ownership check and queries or updates a task by ID. | **RESOLVED in repository contracts/implementations.** Actor ID is required and owner/admin predicates are applied. PostgreSQL execution was not performed; live integration tests remain skipped and must use an approved isolated target. |
| MED-07 | 🟡 MEDIUM | `src/identity/models.py:50-63`; `src/data_access/supabase_repo.py:148-200`; `tests/phase9/resilience/test_resilience_and_recovery.py:52-103` | Profile response rows needed strict shape, role, count, and verified-subject validation. **Precondition:** a profile provider returns malformed, duplicate, invalid-role, or wrong-subject records. | **RESOLVED locally.** Malformed, duplicate, unexpected-identity, and invalid-role records fail closed. No live PostgREST request was made. |

No unresolved High code vulnerability was confirmed after remediation. The
open High items above are readiness and external approval gates, not claims
that production exploitation was demonstrated.

## Domain-by-domain assessment

| Domain | Result | Evidence / remaining work |
|---|---|---|
| Architecture and approved agents | **PARTIAL** | NEXUS with FINN, SHERLOCK, and ATLAS is retained. No additional agent was introduced. |
| Authentication | **PARTIAL** | JWT signature/issuer/mandatory-audience validation and strict server-side profile resolution are locally tested. Live Supabase/JWKS behavior was not tested. |
| Authorization and role boundaries | **PARTIAL** | Central `PermissionEngine` and `ApprovedToolGateway` enforce role/tool/scope/field checks; task ownership and approval visibility are also enforced at repository/service boundaries. Database enforcement via M2 roles/RLS is missing. |
| Customer/data isolation | **PARTIAL / HIGH GAP** | Non-admin customer-scoped calls now fail closed without a trusted server-resolved allowlist, and requested IDs must be members of the supplied allowlist. Business scope cannot retrieve individual account/transaction records. No trusted scope resolver, M2 database RLS, or live cross-customer denial evidence exists. |
| PostgreSQL persistence | **PARTIAL / BLOCKED** | M1 pool/repositories, unit of work, transaction timeouts and fencing-token sequence exist. No live isolated DB integration run or shared migration approval. |
| Migration and rollback | **REVIEWED, NOT EXECUTED** | M1 migration is schema-scoped and transaction-wrapped; rollback drops known `agent_system` objects and ends with `RESTRICT`. Rollback is destructive to NEXUS data and untested against a restore. |
| Redis reliability and rate limiting | **NOT IMPLEMENTED / HIGH GAP** | Rate limiter is in-memory. No Redis client, distributed lock or distributed queue implementation; no outage/failover evidence. |
| Worker and task recovery | **NOT IMPLEMENTED / HIGH GAP** | Task dispatch uses `asyncio.create_task` in the web process. No separate worker, durable outbox publisher, or crash-reclaim evidence. |
| LangGraph persistence | **NOT IMPLEMENTED / HIGH GAP** | Graph defaults to `MemorySaver`; no durable checkpoint store, serializer allowlist, or resume-time revalidation. |
| Approval and execution safety | **PARTIAL** | HITL approval and separate execution paths exist; M1 schema constrains execution to mock mode. No live persistence or staging execution validation. |
| FinSight/RAG integration | **NOT VERIFIED** | Interfaces and configuration placeholders exist; no verified typed HTTP client or staging contract test. |
| Logging and observability | **PARTIAL** | Structured logging, correlation IDs, and sensitive-key redaction exist. Metrics, alerting, and operational dashboards were not found. |
| Performance and resource limits | **PARTIAL** | PostgreSQL pool bounds/timeouts and aggregate connection-budget validation exist. No load or multi-worker capacity test. |
| Dependency security | **NOT VERIFIED** | No dependency vulnerability scan was run. |
| Deployment configuration | **NOT IMPLEMENTED / BLOCKED** | Dockerfile starts the web service only. No `render.yaml`, worker entrypoint, or GitHub Actions workflow was found. |
| Backup and disaster recovery | **BLOCKED** | No full dump, checksum, isolated restore, or Storage object export exists. Execution was waived for this task; the waiver is not risk acceptance or recovery evidence. |
| CI/CD and rollback | **PARTIAL / NOT VERIFIED** | Local tests and a reviewed M1 rollback script exist. No release workflow, staging release, or rollback exercise. |

## M1 migration and rollback inventory

The migration transaction creates only `agent_system` objects: one fencing
sequence, nine tables, indexes/constraints, and the audit trigger/function.
The trigger function has an empty `search_path`; no `SECURITY DEFINER`
function is present. It revokes `PUBLIC`, `anon`, and `authenticated`
privileges from the new schema objects. No existing `public`, `auth`, or
`storage` objects are targeted. Database roles and RLS are deferred to M2 and
remain a production blocker.

The rollback is destructive to all NEXUS data in `agent_system`. It drops
the known tables/function/sequence in dependency order, then uses
`DROP SCHEMA ... RESTRICT`; it cannot cascade into other schemas, and unknown
objects or external dependencies stop the rollback. The migration uses
`IF NOT EXISTS` and `CREATE OR REPLACE FUNCTION`, so a pre-existing
`agent_system` schema is a stop condition and the fresh collision check is
mandatory. Neither SQL script was executed.

## M1 remediation verification

The test isolation guard accepts only `agent_system_test` or a suffixed
variant. It resolves the effective psycopg URI target and rejects query and
process-environment overrides for host/address, port, database, service and
related target settings. It compares host/port/database independent of user,
normalizes loopback aliases, and requires a process-only application DSN for
destructive integration tests.

The fixture now removes known test-schema objects only and uses `RESTRICT`,
not `CASCADE`. The rollback script has the same dependency-safe behavior. The
ASGI module app and Phase 10 settings constructors disable implicit dotenv
loading; app dependencies reuse that resolved settings object. App lifespan
cleanup runs if pool startup fails.

Regression coverage verifies DSN and environment overrides, same-target/
different-user comparison, required application DSN, restrictive cleanup,
rollback statements, and startup cleanup. Three live PostgreSQL tests were
skipped; no database was accessed. All tests are isolated from implicit
dotenv loading, including the legacy test modules.

## Validation results

- `ruff check src tests`: passed.
- `mypy src`: passed, 100 source files.
- `pytest -q`: 419 passed, 3 skipped (live PostgreSQL integration tests);
  LangGraph emitted one pending-deprecation warning.
- Focused local security-hardening regressions: 109 passed, one existing
  LangGraph pending-deprecation warning.
- Agent-specific tests: FINN 20 passed, SHERLOCK 9 passed, ATLAS 14 passed,
  NEXUS orchestration/API 13 passed.
- Test AST check found no `Settings` constructor without `_env_file=None`
  and no implicit zero-argument `create_app()` call.
- Loopback smoke test: Uvicorn started on `127.0.0.1` with `_env_file=None`
  and memory persistence; health, readiness, and OpenAPI returned HTTP 200;
  task-route registration and unauthenticated 401 were verified; graceful
  lifespan shutdown passed. Readiness is configuration-derived, not a live
  health check.
- `git diff --check`: passed.
- Unopened psycopg pool close check: passed without opening a connection.
- Full suite was run after disabling dotenv loading in every test settings
  constructor and removing database credentials/target overrides from the
  test process.
- New audit documentation static checks: passed, links resolve.

These results are local/offline evidence only and do not establish live
database, staging, deployment, or production readiness.

## Required owner actions

1. Provide authorized evidence of a full logical database backup, archive
   validation, and SHA-256 checksum.
2. Provide an isolated restore record with schema/object/row/constraint/
   sequence/function verification.
3. Separately export and verify actual Supabase Storage object files.
4. Provide dated Dashboard evidence that `agent_system` is absent from
   PostgREST Exposed Schemas.
5. Provide a fresh, target-verified read-only collision check immediately
   before migration review.
6. Acknowledge the shared-project risk and separately authorize the exact M1
   migration only after the above evidence is complete.

The user waived backup, restore, and Storage-export execution for this task.
Those items remain unperformed and unverified, the project owner has not
supplied the required external evidence, and no risk acceptance or migration
authorization was implied.

## Final recommendation

**NOT READY.** Keep
`PERSISTENCE_BACKEND=memory`; do not execute the M1 migration or rollback,
begin database-dependent M2 work, create infrastructure, or deploy. Reassess
only after M1 owner evidence and approvals are complete and M2-M8 exit
criteria have been implemented and verified. Migration execution remains
unauthorized; M2 remains blocked.
