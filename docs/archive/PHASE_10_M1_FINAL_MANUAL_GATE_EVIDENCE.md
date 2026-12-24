# Phase 10 M1 Final Manual-Gate Evidence

**Project:** FinSight AI - NEXUS Autonomous Multi-Agent System
**Evidence date:** 2026-12-14
**Scope:** Backup, restore, PostgREST exposure, collision, migration, and rollback verification before the M1 shared-project migration gate.
**Final recommendation:** **BLOCKED**

No M1 migration, rollback, `agent_system` schema creation, PostgREST configuration change, PostgreSQL persistence enablement, deployment, or destructive database test was executed.

A user instruction waived backup, restore, Storage-export, credentialed
database, and infrastructure operations for the subsequent audit task. No
backup, restore, or Storage export was performed. This scope waiver is not
risk acceptance, does not verify recovery, and does not remove the conditions
for later migration approval.

## A. Backup evidence

| Evidence item | Result |
| --- | --- |
| PostgreSQL client | `pg_dump`, `pg_restore`, and `psql` 18.6 |
| Source server | PostgreSQL 17.11 on the configured Supabase source |
| Connection method | Supabase PostgreSQL pooler connection is configured in the local environment |
| Source target verification | Read-only session confirmed the configured database target, connected user, and server version |
| Read-only inventory | Visible catalog objects include 24 public tables, 27 auth tables, and 10 storage tables |
| Intended logical scope | Database-accessible schemas and data definitions, including available `public`, `auth`, and `storage` metadata |
| `agent_system` source state | Absent; no existing tables, sequences, or routines were found |
| Backup filename and location | **Not created; backup operation waived for this task** |
| Backup format | Not created; intended format is custom-format `pg_dump` |
| Backup size | Not available |
| SHA-256 checksum | Not available |
| Archive validation | Not available |
| Backup creation timestamp | Not available |

No full logical backup was written. Backup execution was waived by the user for
this task; independently, no verified encrypted-at-rest destination or
isolated restore target was evidenced. Cluster-global roles and server-level
configuration are not included by ordinary `pg_dump`; any required
role/grant recovery must be handled separately with authorized tooling.

**Included in a future full dump:** database-accessible schemas and data for the connected source role. This must not be described as a full project backup until Supabase-managed data and Storage objects are addressed explicitly.

**Excluded or not independently covered:** Supabase Storage object bytes, cluster-global roles and configuration that ordinary `pg_dump` cannot access, secrets and external provider configuration, and any schema or object outside the connected role's permissions.

## B. Restore evidence

| Evidence item | Result |
| --- | --- |
| Restore target identity | **Not verified** |
| Isolation verification | **Not verified** |
| Local PostgreSQL listener | PostgreSQL 18 service is running locally, but this does not prove any local database is isolated or disposable |
| `NEXUS_TEST_DATABASE_URL` | Not configured |
| Restore result | Not performed |
| Schema verification | Not performed |
| Row-count verification | Not performed |
| Constraint and sequence verification | Not performed |
| Function and trigger verification | Not performed |
| Restore warnings | Not applicable; restore was not attempted under the user-directed waiver |

No restore was attempted. The live/shared database and any unproven local database were not used as restore targets.

## C. Supabase Storage evidence

| Evidence item | Result |
| --- | --- |
| Storage metadata schema | Visible to the configured source role |
| Storage buckets | 4 bucket records found in read-only catalog/data inspection |
| Storage object metadata | 16 object metadata records found |
| Actual bucket object files | **Not backed up** |
| Storage object backup verification | **NOT VERIFIED** |

A PostgreSQL dump can include `storage` metadata but does not retrieve the underlying Supabase Storage object bytes. A separate authenticated bucket export procedure is required, with object counts or manifest verification, before complete recovery can be claimed.

## D. PostgREST evidence

| Evidence item | Result |
| --- | --- |
| `agent_system` excluded from Exposed Schemas | **NOT VERIFIED** |
| Browser evidence | Supabase Dashboard opened to the sign-in page; no authorized project session was available |
| Configuration change | None |

The user must manually inspect **Project Settings - API / Data API - Exposed Schemas** and confirm that `agent_system` is absent. Evidence should be a dated screenshot or verifiable dashboard export retained outside the Git repository.

## E. Collision check

`scripts/db/pre_migration_collision_check.sql` was inspected before execution. It contains only `SELECT` and catalog-inspection statements and no DDL, DML, role change, or destructive operation.

It was executed unchanged inside an explicit read-only transaction against the currently configured Supabase source. Relevant output:

```text
postgres_version=PostgreSQL 17.11
agent_system_schema_exists=false
agent_system_tables=none
agent_system_sequences=none
agent_system_routines=none
client_roles=anon,authenticated
public_table_count=24
auth_table_count=27
storage_table_count=10
```

The expected collision precondition was satisfied at inspection time. This result is not migration authorization and does not establish backup or restore readiness.

## F. Migration review

### Migration scope

`migrations/0001_milestone1_agent_system_core.sql` is wrapped in `BEGIN` and `COMMIT`. Static review found no `public.`, `auth.`, or `storage.` object qualification and no existing FinSight data operation.

The migration creates or configures:

- `agent_system` schema;
- `fencing_token_seq`;
- nine NEXUS tables;
- task, outbox, approval, verification, and audit indexes;
- NEXUS-specific constraints;
- append-only audit trigger `trg_audit_logs_append_only`;
- function `agent_system.prevent_audit_mutation()` with an empty `search_path`;
- default revocations from `PUBLIC`, `anon`, and `authenticated`.

No `SECURITY DEFINER` function is introduced. Existing FinSight objects and data are not referenced or modified.

### Rollback scope

`scripts/db/rollback_agent_system.sql` is transaction-wrapped and drops only
the known `agent_system` tables, the audit trigger function, the fencing
sequence, and finally the schema using `RESTRICT`. It does not use `CASCADE`.
Unknown objects or external dependencies prevent the final schema drop. The
rollback remains destructive to persisted NEXUS data in those owned objects.
The script was reviewed and not executed.

It does not name `public`, `auth`, `storage`, or another application schema.

### Privilege review

The migration explicitly revokes schema, table, sequence, and function access from `PUBLIC`, plus `anon` and `authenticated` where those roles exist. No unintended grant was found. Least-privilege M2 roles and RLS remain separate future work.

### Identified risks

- Full database recovery evidence is absent.
- No isolated restore evidence exists.
- Supabase object files are not covered by the database dump.
- PostgREST exposure remains manually unverified.
- Shared-project schema collision may change if the project is modified after this check.
- Rollback would destroy persisted NEXUS data.
- PostgreSQL runtime persistence remains disabled until M2 controls are implemented and separately approved.

## G. Approval-gate matrix

| Gate | Status | Evidence or required action |
| --- | --- | --- |
| Full logical database backup | **BLOCKED** | User waived execution for this task; no dump or verified destination exists, and the pre-migration condition remains open |
| Backup checksum and archive validation | **NOT VERIFIED** | Requires a completed dump |
| Isolated restore | **BLOCKED** | User waived execution for this task; requires a completed backup and verified disposable restore target |
| Restored schema, rows, constraints, sequences | **NOT VERIFIED** | Requires restore test |
| Supabase Storage metadata awareness | **VERIFIED** | 4 buckets and 16 object metadata records identified |
| Supabase Storage object-file recovery | **REQUIRES USER ACTION** | Separate bucket backup and verification required |
| PostgREST exclusion of `agent_system` | **REQUIRES USER ACTION** | Manual dashboard check and dated evidence required |
| Read-only collision check | **VERIFIED** | `agent_system_schema_exists=false`; no conflicting objects found |
| Migration scope and privilege review | **VERIFIED** | Dedicated-schema scope and explicit revocations reviewed |
| Rollback scope and impact review | **VERIFIED** | Only `agent_system` is dropped; NEXUS data destruction documented |
| M2 runtime roles, grants, RLS, identity propagation | **BLOCKED** | Not implemented |
| Shared-project risk acknowledgement and migration authorization | **REQUIRES USER ACTION** | User must explicitly approve the exact migration operation |

## H. Final recommendation

**BLOCKED.** Backup and restore were not performed under the user-directed
task waiver. This does not accept the shared-project recovery risk or satisfy
the pre-migration gate.

Do not execute `migrations/0001_milestone1_agent_system_core.sql`. Reopening the migration decision requires:

1. A full logical backup created outside Git to a verified protected destination.
2. SHA-256 verification and successful `pg_restore --list` archive validation.
3. A restore into a proven isolated, disposable PostgreSQL database.
4. Restored schema, row, constraint, sequence, function, trigger, and source metadata checks.
5. A separate authenticated Supabase Storage object export and verification.
6. Manual Supabase Dashboard evidence that `agent_system` is absent from Exposed Schemas.
7. A fresh read-only collision check immediately before migration.
8. Separate explicit user acknowledgement and authorization for the exact shared-project migration.
