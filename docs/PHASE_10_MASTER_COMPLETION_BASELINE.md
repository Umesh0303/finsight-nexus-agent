# Phase 10 Master Completion Baseline

**Project:** FinSight AI - NEXUS Autonomous Multi-Agent System
**Baseline date:** 2026-12-14
**Repository:** `main` at `bd3b586b3707460a9d9032b0c49fda39a418dc93`
**Decision:** **NOT READY FOR CONTROLLED DEPLOYMENT**

## Scope and safety

This is a repository-only baseline. No `.env` file was directly opened and no
secret value was intentionally printed or extracted. During remediation, we
discovered that the initial Phase 10 test run included `Settings()` calls
using the default `.env` source; Pydantic may have parsed `.env` if present.
No values were observed in test output. Those test constructors now disable
dotenv loading. All test settings constructors now use `_env_file=None`;
the full suite has been rerun with database credentials and PostgreSQL target
overrides removed from the test process. A prior test run may have parsed
`.env`, but no values appeared in output and no `.env` file was read during
this review.
`NEXUS_TEST_DATABASE_URL` and `PERSISTENCE_BACKEND` were checked for
process-environment presence only; both were unset. No external/shared
database was connected to. An offline negative-path test attempts the
loopback address `127.0.0.1:59999` and asserts connection failure. The source
default remains `persistence_backend="memory"`.

The existing worktree was already dirty, with numerous tracked modifications
and untracked Phase 10 documents, M1 code, migrations/scripts, and tests.
Unrelated existing changes were preserved. This review added dotenv-isolation
arguments to test settings constructors and updated Phase 10 audit/evidence
documentation. The complete inventory is the live `git status
--short --untracked-files=all` at the time of this review.

## Validation evidence

| Check | Result |
|---|---|
| Ruff, `src` and `tests` | Passed |
| Mypy, `src` | Passed; 100 source files |
| Full test suite | 404 passed, 3 skipped |
| Skip reason | Live PostgreSQL integration tests were not run; database credentials and `NEXUS_TEST_DATABASE_URL` were unset |
| Warning | LangGraph emitted a pending-deprecation warning about `allowed_objects` |

These checks do not prove cloud integration, database migration readiness,
staging behavior, or production fitness.

## Existing uncommitted code review

The pre-existing tracked diffs were reviewed and left unchanged. They add
PostgreSQL dependencies, backend-selectable repository wiring, connection
budget and timeout settings, PostgreSQL pool lifecycle management, and test
settings isolation. The application configuration still defaults to memory.
No external/shared PostgreSQL connection was opened; the offline negative
test only attempts the closed loopback port described above. The test changes include a temporary
dotenv-isolation case and dynamic timestamps for approval fixtures. No
change in these diffs closes the M1 shared-project evidence gates or
implements M2-M8 deployment requirements.

The M1 test-safety review identified that destructive integration tests could
select any non-reserved schema and that some test-only `Settings()` calls
could load dotenv implicitly. The test guard now requires the dedicated
`agent_system_test` namespace (optionally suffixed), uses process-environment
only for the application DSN comparison, and passes `_env_file=None` for
test settings. Regression tests cover the schema restriction and DSN resolver.

## Milestone snapshot

| Milestone | Baseline status | Evidence-based summary |
|---|---|---|
| M1 - PostgreSQL repositories | **PARTIAL / GATED** | Local database layer, repositories, migration and offline safeguards exist. Backup, checksum, isolated restore, fresh collision, and PostgREST evidence are missing. Migration remains unexecuted. |
| M2 - Shared Supabase RLS and roles | **BLOCKED** | No M2 migration or live RLS/role/profile-RPC verification is evidenced. |
| M3 - Redis coordination | **BLOCKED** | No Redis implementation or dependency; current rate limiting is in-process. |
| M4 - Worker and durable graph | **BLOCKED** | Tasks use web-process `asyncio.create_task`; graph defaults to `MemorySaver`; no durable checkpoint or worker is evidenced. |
| M5 - Render infrastructure | **BLOCKED** | No `render.yaml` or staging service configuration is present; Dockerfile starts only Uvicorn web. |
| M6 - FinSight/RAG integration | **BLOCKED** | Interfaces/configuration exist, but no verified typed RAG HTTP client or contract evidence is present. |
| M7 - Staging deployment | **NOT STARTED / BLOCKED** | No staging deployment evidence. |
| M8 - Staging security and reliability | **NOT STARTED / BLOCKED** | No staging load, failover, JWKS rotation, or PITR drill evidence. |
| M9 - Production-readiness review | **NOT READY** | M1-M8 gates and owner approvals remain open. |

Detailed evidence and exit criteria are in
[`PHASE_10_MASTER_PROGRESS_TRACKER.md`](./PHASE_10_MASTER_PROGRESS_TRACKER.md)
and the M1-M9 audit records.

## M1 evidence boundary

The repository includes `src/data_access/db.py`,
`src/data_access/postgres_repos.py`,
`migrations/0001_milestone1_agent_system_core.sql`, and M1 safeguard tests.
The offline Phase 10 tests, Ruff, and Mypy passed. Static migration review
records a transaction-wrapped, `agent_system`-scoped change set with explicit
privilege revocations and a schema-only rollback target.

The prior manual evidence document reports a historical read-only collision
check and catalog inventory, but that result is not fresh evidence from this
baseline. It also explicitly records no completed full backup or isolated
restore, Supabase Storage object bytes not backed up, and PostgREST exposure
not verified. Those gates remain open; no new DB access was attempted.

Backup, restore, and Storage-export operations were waived by the user for
this task and were not performed. This waiver is not risk acceptance, does
not verify recovery, and does not remove any pre-migration condition.

See [`PHASE_10_M1_FINAL_MANUAL_GATE_EVIDENCE.md`](./PHASE_10_M1_FINAL_MANUAL_GATE_EVIDENCE.md)
and [`PHASE_10_M1_FINAL_BACKUP_EXECUTION_CHECKLIST.md`](./PHASE_10_M1_FINAL_BACKUP_EXECUTION_CHECKLIST.md)
for historical evidence and operator prerequisites.

## Cross-cutting readiness risks

- Shared Supabase project means schema separation does not isolate FinSight
  from resource, connection-pool, or project-wide recovery blast radius.
- Project-wide PITR or restore can roll back both FinSight and NEXUS data.
- In-memory rate limiting and graph checkpointing do not support durable,
  multi-worker production operation.
- Web-process background task execution can be lost on process restart.
- `/ready` reports configuration-derived checks and does not establish live
  dependency health.
- No staging, load, disaster-recovery, or production operations evidence is
  available in this repository baseline.
- Existing planning documents contain earlier approval/readiness statements;
  those are not current approvals and do not supersede this evidence-based
  status.

## Safety disposition

Keep PostgreSQL persistence disabled, do not execute the M1 migration or
rollback, do not proceed with database-dependent M2, and do not deploy.
Continue only after the project owner completes the explicit M1 gates and
approves the shared-project risk and exact next operation.
