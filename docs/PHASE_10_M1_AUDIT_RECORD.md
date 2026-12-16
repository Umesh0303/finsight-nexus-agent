# Phase 10 M1 Audit Record - PostgreSQL Repository Layer

**Status:** **LOCAL CODE REVIEW VERIFIED / M1 OWNER GATE BLOCKED**
**Evidence date:** 2026-12-14

## Evidence reviewed

- Local `PostgresDatabase`, repository adapters, schema safety helpers, and
  `0001_milestone1_agent_system_core.sql`.
- Migration safeguards, destructive-test fixture, connection-pool lifecycle,
  rollback, and repository tests under `tests/phase10`.
- Historical report [`PHASE_10_M1_FINAL_MANUAL_GATE_EVIDENCE.md`](./PHASE_10_M1_FINAL_MANUAL_GATE_EVIDENCE.md).
- Current offline validation: Ruff passed, Mypy passed (100 source files),
  full test suite 419 passed / 3 live-DB tests skipped.

The implementation uses bounded `AsyncConnectionPool`, transaction-scoped
unit-of-work behavior, `prepare_threshold=None`, and a database sequence for
fencing tokens. The migration is transaction-wrapped and targets
`agent_system`; it revokes privileges from default/public client roles. The
rollback now drops known `agent_system` objects in dependency order and uses
`RESTRICT`, so unknown objects or external dependencies prevent the schema
drop. It remains destructive to NEXUS data and was not executed.

## Independent audit and remediation

The independent review reproduced a **High** DSN-target bypass: libpq query
parameters could override URI host/database values, while target comparison
included username and missed loopback aliases. The validator now parses the
effective psycopg connection info, rejects target-changing query parameters
and PostgreSQL target-override environment variables, compares host/port/
database independent of username, and requires a process-only application
DSN for destructive integration tests. Regression cases cover host, hostaddr,
port, database, service, service-file, user and routing overrides, target
environment variables, loopback aliases, and a missing application DSN.

The test schema guard permits only `agent_system_test` or a suffixed variant.
Fixture cleanup now drops known test objects only and uses `RESTRICT`; it
cannot cascade to dependent objects outside that namespace. The rollback
script uses the same fail-closed approach. Phase 10 settings constructors
disable dotenv loading, and the module ASGI app is initialized with
`Settings(_env_file=None)`. Its FastAPI settings dependency returns the app's
resolved settings rather than reading the default dotenv source. The
application lifespan closes its pool even if startup fails.

Ruff and Mypy passed; the full suite passed with 419 passed and 3 live-DB
tests skipped (one existing LangGraph pending-deprecation warning). A
focused hardening suite passed with 109 tests. A loopback Uvicorn check
verified health, readiness, OpenAPI, task-route registration, unauthenticated
401 behavior, and graceful lifespan shutdown in memory mode. A connection-free
runtime check confirmed that an unopened psycopg pool can be closed. No shared
or live database was used.

A separate local application security review found that customer-scoped
non-admin requests could omit the server-resolved customer allowlist. The
permission engine now fails closed with `customer_scope_not_resolved` when
that trusted scope is absent and verifies every requested ID against it when
present. Business scope no longer permits individual account balances or
transaction records. The API has no trusted case/customer scope resolver, so
these local safeguards intentionally make affected non-admin requests fail
until that resolver and M2 database RLS are implemented and verified. This
application change does not satisfy the M1 database or owner-approval gates.

A subsequent local security-hardening pass requires configured JWT audience
validation, re-resolves task-owner identity immediately before background
execution, enforces task ownership in repository methods, applies consistent
approval visibility rules, and rejects malformed or mismatched Supabase
profile records. These changes have offline regression coverage; they do not
constitute live Supabase or PostgreSQL verification and do not change the M1
owner-gate status.

## Migration inventory and rollback impact

The migration is one `BEGIN`/`COMMIT` transaction. It creates only
`agent_system` objects: the fencing-token sequence; nine tables for tasks,
execution state/outbox, proposals, approvals/decisions, executions,
verification records, and audit logs; their indexes and constraints; and the
append-only audit trigger/function. The trigger function uses an empty
`search_path`; no `SECURITY DEFINER` function is present. `PUBLIC`, `anon`,
and `authenticated` are explicitly revoked from the new schema objects. No
existing `public`, `auth`, or `storage` object is altered, and no data outside
`agent_system` is targeted.

The migration's `IF NOT EXISTS` clauses and `CREATE OR REPLACE FUNCTION`
make the pre-migration collision check essential: an existing
`agent_system` schema must be treated as a stop condition, not reused. The
rollback removes all persisted NEXUS data in the schema. It drops known
objects in dependency order and finishes with `DROP SCHEMA ... RESTRICT`;
unknown objects or external dependencies cause failure rather than cascading
outside the schema. Neither SQL script was executed, so transaction behavior
was reviewed statically only.

## Open evidence and risks

- No full database dump, checksum, archive listing, or isolated restore exists.
- Backup, restore, and Storage-export operations were waived by the user for
  this task and were not performed. The waiver is not risk acceptance and does
  not satisfy any pre-migration recovery condition.
- Storage object metadata was historically observed, but object bytes are not
  covered by the PostgreSQL dump and a separate verified export is absent.
- PostgREST exclusion remains unverified by Dashboard evidence.
- The earlier collision output is historical, not a fresh pre-migration check.
- M1 migration and rollback were not executed.
- Local tests do not establish Supabase pooler behavior or live RLS/privileges.
- The database migration does not implement M2 roles or row-level security;
  app-layer authorization is not a substitute for database enforcement.
- The DSN guard compares canonical textual targets; an owner must still ensure
  that any approved non-Supabase DNS alias cannot resolve to a shared/live
  database. Live target identity was not checked.

## Exit gate

**BLOCKED.** An authorized operator must complete the checklist's backup,
restore, Storage, Dashboard, and fresh collision prerequisites; the owner must
review the shared-project risk and separately authorize the exact migration.
The user-directed waiver means backup/restore work was not performed; it does
not accept the recovery risk or satisfy the gates. No database-dependent M2
work is authorized by this audit.
