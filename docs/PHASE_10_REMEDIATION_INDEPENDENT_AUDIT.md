# Phase 10 M1 Remediation Independent Audit

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Audit date:** 2026-12-14
**Audit mode:** Local, read-only implementation review plus non-destructive validation. No database connection, migration, backup, restore, deployment, or live FinSight request was executed.
**Verdict:** **BLOCKED** for the shared-Supabase M1 migration. The local remediation is approved with conditions, but mandatory migration evidence and isolated live-PostgreSQL evidence are still absent.

## Scope and method

This review independently inspected the current implementation rather than relying on earlier reports. The review covered `src/data_access/test_safety.py`, `src/data_access/db.py`, `src/data_access/postgres_repos.py`, `src/config/settings.py`, the FastAPI lifespan and dependency wiring, the M1 migration and database scripts, the Phase 10 tests, and the reported Phase 9 regression.

The audit also compared the remediation claims with current code and reran the complete local validation suite. Earlier reports contain historical test counts and findings; the evidence in this report reflects the current working tree only.

## Verified controls

- Test-target validation extracts Supabase project references from direct hosts (`db.<ref>.supabase.co`) and pooler usernames (`<role>.<ref>`). A same-project test target is rejected before a host allowlist can authorize it, including direct-versus-pooler and pooler-versus-pooler combinations.
- Remote Supabase DSNs without a valid project reference are rejected. The remediation now also normalizes malformed DSNs, invalid ports, and malformed configured application DSNs into the fail-closed `TestEnvironmentSafetyError` path.
- Remote destructive tests require an explicit host allowlist and blocked-host list. The fixture checks these controls before opening a pool or dropping its isolated schema.
- The aggregate NEXUS database budget is validated as `(API instances × API workers × API pool) + (worker instances × worker pool) + auxiliary connections`. Defaults are 12 of 15 permitted connections. API and worker pools select independent maximum sizes, and invalid runtime pool roles are rejected.
- PostgreSQL pool configuration uses `autocommit=False`, bounded connection and statement/lock timeouts, and `prepare_threshold=None`. FastAPI opens the pool at startup and closes it after background-task draining during shutdown.
- Repository SQL qualifies the validated schema with `psycopg.sql.Identifier`; source code contains no hardcoded `agent_system.` query in the production repositories. Task creation, execution-state creation, and outbox creation use one unit-of-work transaction. Claims use `FOR UPDATE ... SKIP LOCKED`; terminal writes and execution writes enforce fencing tokens.
- The migration is transaction-wrapped, uses the dedicated `agent_system` schema, and contains no `public.`, `auth.`, or `storage.` qualification. It creates the expected persistence objects, append-only audit trigger, and default privilege revocations. The collision and post-migration scripts are read-only; rollback drops known owned objects and ends with `DROP SCHEMA ... RESTRICT`, is destructive to NEXUS data, and is not automatic.
- `PERSISTENCE_BACKEND` remains defaulted to `memory`. The environment template now makes that M1 safety default explicit and documents isolated-test controls.

## Findings and remediation status

| ID | Severity | Finding | Status |
| --- | --- | --- | --- |
| M1-AUD-01 | Medium | Live integration assertions created `agent_system_test` but two direct SQL assertions targeted `agent_system`, so a configured isolated test database would test the wrong schema. | Remediated. Test-only SQL is now dynamically qualified with the fixture schema. |
| M1-AUD-02 | Medium | Malformed DSNs could raise parser-specific `ValueError` exceptions, and a malformed configured `DATABASE_URL` was not consistently rejected by the isolation gate. | Remediated. Parsing now validates scheme, host, database path, and port and fails closed with the safety exception. |
| M1-AUD-03 | Low | `TestEnvironmentSafetyError` triggered an avoidable pytest collection warning because its name begins with `Test`. | Remediated. It is explicitly marked non-test. |
| P9-REG-01 | Medium | The reported Phase 9 approval-security test seeded an action at a hardcoded 2026-12-13 time but evaluated it against wall-clock time. On 2026-12-14 the proposal had expired before authorization assertions ran. | Remediated and reproduced. The test now uses one current evaluation time for both proposal creation and evaluation. |
| M1-GATE-01 | High | No verified full logical FinSight backup, tested restore evidence, or approved equivalent backup strategy has been supplied. `backup_agent_system.ps1` is schema-scoped and is not a full FinSight backup. | Open manual gate. Do not execute the M1 migration. |
| M1-GATE-02 | High | M2 least-privilege runtime identities, grants, RLS, and transaction-local identity propagation do not yet exist. | Open architecture prerequisite. Keep PostgreSQL persistence disabled. |
| M1-GATE-03 | Medium | The three live PostgreSQL integration tests are skipped because `NEXUS_TEST_DATABASE_URL` is unset. | Open evidence gap. Run only against a genuinely isolated, non-shared test database after it is configured. |
| M1-GATE-04 | Low | PostgREST exposed-schema configuration cannot be verified from this repository. | Open manual check. Confirm `agent_system` is absent from Supabase Data API exposed schemas before migration. |

## Test and audit evidence

Commands were run from the project root on 2026-12-14.

- `.venv\\Scripts\\ruff.exe check src tests` — passed.
- `.venv\\Scripts\\mypy.exe src` — passed: `Success: no issues found in 100 source files`.
- `.venv\\Scripts\\pytest.exe -q tests\\phase9\\security\\test_http_security_and_log_redaction.py tests\\phase10` — `35 passed, 3 skipped, 1 warning`.
- `.venv\\Scripts\\pytest.exe -q` — `380 passed, 0 failed, 3 skipped, 1 warning`.
- Migration static isolation check for forbidden `public.`, `auth.`, and `storage.` schema qualifications — passed.
- Source, test, migration, script, and documentation secret-pattern scan — `0 matches`.
- `git diff --check` — passed.

The three skipped tests are the live PostgreSQL integration tests guarded by `NEXUS_TEST_DATABASE_URL`; no destructive integration test was attempted. The single warning originates in the installed LangGraph dependency and concerns a future default change for `allowed_objects`; it is not a project test failure.

## Required approval-gate evidence

Before the shared FinSight Supabase M1 migration can be proposed for approval, provide all of the following:

1. A verified full logical backup covering the necessary FinSight schemas, including `public` and relevant Supabase-managed data, or an explicitly approved equivalent strategy.
2. A documented restore procedure and evidence of a restore verification in an isolated environment.
3. Manual confirmation that `agent_system` is not configured as a PostgREST/Data API exposed schema.
4. Read-only output from `scripts/db/pre_migration_collision_check.sql`, showing that no `agent_system` objects would be overwritten or collided with.
5. Review confirmation for `migrations/0001_milestone1_agent_system_core.sql` and `scripts/db/rollback_agent_system.sql`, including acknowledgement that rollback destroys NEXUS schema data.
6. Confirmation that the shared-project risk is understood.

No remote M1 operation is approved by this report. After the required evidence is supplied, the next action is an explicit approval request that names the migration, target environment, impact, backup and rollback plan, and the remaining risks. PostgreSQL runtime persistence must remain disabled until M2 roles and RLS are implemented, audited, and separately approved.
