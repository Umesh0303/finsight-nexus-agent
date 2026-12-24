# Phase 10 M1 Backup and Database Connectivity Blocker Report

**Date:** 2026-12-14
**Scope:** Diagnose the reported connectivity/collision-check blocker and define safe prerequisites for a full backup and isolated restore.
**Outcome:** **BLOCKED** for a fresh credential-backed connectivity test, full backup, and restore. No database or infrastructure was modified.

No migration, rollback, backup, restore, Docker container, software installation, or remote infrastructure change was performed. `PERSISTENCE_BACKEND` was not changed.

## 1. PostgreSQL connectivity diagnosis

### Exact observed failure

The first previous PowerShell invocation failed during PowerShell parsing, before `psql` could run:

```text
Category: PowerShell ParserError
Message: No characters are allowed after a here-string header but before the end of the line.
```

The command placed SQL on the same line as the PowerShell here-string opener. This was a command-construction error, not a PostgreSQL connection error.

The corrected subsequent read-only `psql` invocation completed successfully (exit code 0) and returned the PostgreSQL 17.11 server version and source session metadata. The earlier collision-check report also records a successful read-only check. Therefore, the available evidence does **not** show a PostgreSQL DNS, TCP, SSL, authentication, or timeout failure. No PostgreSQL error category/message was captured in that earlier successful invocation.

### Current bounded diagnostics

A fresh credential-backed diagnostic could not be run: the required access to read/parse `.env` values was denied by the execution permission gate. That action was not retried or bypassed. No DSN or credential value is included here.

| Diagnostic | Current result |
| --- | --- |
| Target hostname/DNS resolution | **Not rechecked**; would require the blocked configured-host lookup |
| Remote port reachability | **Not rechecked**; would require the blocked configured-host lookup |
| SSL/TLS requirement and negotiated state | **Not verified** in the prior successful query; its SQL did not inspect `pg_stat_ssl` |
| Authentication | Historical successful `psql` query proves it worked for that invocation; current credentials were not reread or retested |
| Connection timeout | No timeout failure was observed; prior successful command used a bounded connection timeout |
| Current source identity | Historical report identifies the configured source as the intended Supabase database; no fresh identity check was made |

**Sanitized error for this attempt:** credential-file read was denied before a PostgreSQL diagnostic could be constructed or sent. This is an execution permission blocker, not a PostgreSQL error.

### Safe resolution

An authorized operator can rerun a single bounded read-only check using the existing approved credential mechanism, without printing credentials:

1. Confirm the source target against the intended Supabase project using the approved credential store.
2. Resolve the configured hostname and test the configured port with a short timeout.
3. Use `sslmode=require` for a Supabase TLS-required connection and verify the negotiated session TLS state from a read-only query.
4. Run `psql` with a bounded `connect_timeout` and a read-only transaction; capture only sanitized stderr and exit status.
5. Do not put a password or full DSN in process arguments, shell history, reports, or logs. Use an approved protected password/service file or credential provider.

Do not repeat connectivity tests indefinitely. The historical successful connection means a new test is not necessary to explain the earlier command-parser failure; it is only needed if current connectivity assurance is required.

## 2. Isolated restore environment

| Check | Result |
| --- | --- |
| Docker CLI | Not found |
| Docker daemon | Not checked because no CLI is installed |
| Local PostgreSQL | PostgreSQL 18 Windows service is running; TCP port 5432 is open |
| Free space on C: | 247,878,942,720 bytes at the latest check |
| BitLocker status | Query returned `Access denied`; encryption at rest is **not verified** |
| Safe isolated restore target | **Not established** |

The local PostgreSQL service/listener is not proof of an isolated, disposable database and was not used. Docker was not installed or started. The available disk-space reading alone is not a storage-capacity/safety approval for a full database dump and restore.

### Proposed container only after prerequisites are approved

If Docker becomes available, first verify the image/version and available disk capacity, choose a unique container and named volume, and ensure the dump is stored on an approved encrypted local volume. A suitably isolated pattern is a PostgreSQL container with `--network none`, **no published ports**, and one dedicated named volume. Copy the dump into it and run `pg_restore`/`psql` with `docker exec` over the container's local socket. Use only a throwaway local database identity; do not inject production credentials or source connection details.

Illustrative procedure (not executed):

```powershell
docker volume create nexus-m1-restore-<unique-id>
docker run --detach --name nexus-m1-restore-<unique-id> `
  --network none `
  --mount source=nexus-m1-restore-<unique-id>,target=/var/lib/postgresql/data `
  -e POSTGRES_HOST_AUTH_METHOD=trust `
  postgres:<verified-compatible-major>
docker cp <protected-backup-file> nexus-m1-restore-<unique-id>:/tmp/source.dump
docker exec nexus-m1-restore-<unique-id> createdb -U postgres restore_check
docker exec nexus-m1-restore-<unique-id> pg_restore --exit-on-error --no-owner --no-acl `
  --dbname=restore_check /tmp/source.dump
```

`trust` is acceptable only for this no-network, temporary isolated container; do not use it on a reachable service. Confirm the container identity, PostgreSQL version, database name, and `--network none` before restoring. After capturing validation evidence and stopping work, clean up only the exact temporary resources created for this test:

```powershell
docker rm --force nexus-m1-restore-<unique-id>
docker volume rm nexus-m1-restore-<unique-id>
```

Do not run this procedure until Docker, image provenance, encrypted dump storage, and sufficient disk capacity have been approved. No restore was attempted.

## 3. Full logical backup preparation

### Scope and limitations

A full database logical dump should omit `--schema` filters so `pg_dump` attempts every database schema and object visible to the connection role, including accessible application schemas and relevant `auth` and `storage` metadata. The prior read-only inventory identified `public`, `auth`, and `storage` tables and Storage bucket/object metadata. The exact dumpable object set must be confirmed from successful dump output and archive listing; inventory visibility alone is not proof of SELECT/backup access.

- Supabase-managed schemas and objects may be permission-restricted, service-managed, or unsuitable for customer-managed restoration. Do not assume a role can dump all of `auth` or `storage`; inspect dump diagnostics and document each exclusion/failure.
- A database dump can include Storage metadata, but not the actual object bytes stored by Supabase Storage. Bucket files need a separate approved authenticated export, manifest/count verification, and protected storage.
- Prior read-only evidence on 2026-12-14 counted 4 Storage buckets and 16 rows of object metadata. Actual object bytes were not exported or verified.
- The prior Supabase Dashboard attempt reached the sign-in page; `agent_system` exclusion from Data API/PostgREST Exposed Schemas remains **not verified**. A user with project access must inspect the setting and retain dated evidence.
- Ordinary `pg_dump` is per-database. It does not include cluster-global roles, role passwords, database-server configuration, Supabase project settings, secrets, or external provider configuration. Use separately approved role/grant recovery material if necessary and available.
- Extensions may depend on server-side extension versions or Supabase-managed components. Inventory extensions and validate compatibility on the restore target; a dump does not install unavailable server packages.

### Permissions and protected connection

The source identity needs permission to connect, read schema definitions, and read the data of all included tables/sequences; ownership or elevated access may be necessary for some objects. Confirm scope and access with the database administrator before starting. Avoid printing secrets in the process command line, terminal transcript, or report. Use a protected PostgreSQL service/password file or approved secret provider, require TLS, and use a bounded connection timeout.

### Proposed command (not executed)

After confirming the intended target, authorized scope, protected destination, unique output name, and connectivity, use the PostgreSQL custom archive format with no schema filter:

```powershell
$env:PGSSLMODE = 'require'
$env:PGCONNECT_TIMEOUT = '10'
pg_dump --dbname='service=nexus-m1-source' --format=custom `
  --file='<approved-encrypted-path>\finsight_pre_m1_<unique-id>.dump'
```

The referenced service must be configured outside the repository and contain no exposed password; use a separately protected password file/credential mechanism. The destination must be outside Git, protected by verified at-rest encryption (for example an approved BitLocker volume), and restricted by filesystem ACLs. Use a new unique filename and verify the destination does not already exist. Do not use the project’s schema-scoped `backup_agent_system.ps1` for this full pre-migration backup.

### Integrity and restore verification (not performed)

After successful dump creation:

1. Record UTC creation time, source PostgreSQL version, `pg_dump` version, exact included/excluded schemas, archive size, and SHA-256 hash in the evidence report.
2. Run `pg_restore --list` and require exit code zero; retain sanitized diagnostics. Archive readability does not prove a successful restore.
3. Restore only into a verified isolated target using a role/ACL strategy appropriate to that target. For a disposable local restore, `--no-owner --no-acl` avoids depending on Supabase roles; it does not validate production grants.
4. Check restored schemas, table definitions, representative row counts without displaying customer rows, sequence state, constraints, indexes, functions, and triggers. Capture warnings and compare object metadata with the archive/source inventory where possible.
5. Never claim database dump coverage for actual Storage object files.

No backup was started: the latest fresh target verification was blocked before credential-backed inspection, and no approved encrypted destination or isolated restore target was established.

## 4. Collision-check diagnosis

`scripts/db/pre_migration_collision_check.sql` was inspected. Every executable statement is `SELECT` over connection metadata, `information_schema`, or PostgreSQL catalogs. There is no DDL, DML, `SET ROLE`, transaction control, or destructive operation in the file. The file itself is read-only.

The previous execution evidence shows the corrected `psql` run succeeded and returned `agent_system_schema_exists=false`, no `agent_system` tables/sequences/routines, and the expected client roles. The earlier failed shell invocation failed at PowerShell parsing before SQL was sent. Thus there is no observed SQL/database collision-check failure to remediate.

**Historical check:** the earlier run was successful and reported the schema absent.
**Fresh check for this report:** not performed; current source target identity could not be reverified without the credential-file read that was denied. Treat the earlier result as historical evidence, not a fresh live pre-migration check.

Any future run should verify its target independently, execute the unchanged SQL inside an explicit `BEGIN READ ONLY` / `ROLLBACK` session, and capture only sanitized output.

## 5. Migration and rollback review

Static review of `migrations/0001_milestone1_agent_system_core.sql` found a transaction-wrapped migration scoped to the NEXUS-owned `agent_system` schema. It defines a fencing-token sequence; nine NEXUS tables (`agent_tasks`, `task_execution_states`, `task_outbox`, `action_proposals`, `approval_requests`, `approval_decisions`, `action_executions`, `verification_records`, and `audit_logs`); related indexes and constraints; and an append-only audit trigger/function. No `public`, `auth`, or `storage` objects are modified, and no existing FinSight data operation was found.

The migration revokes schema/table/sequence/function privileges from `PUBLIC` and conditionally from `anon` and `authenticated`; it grants no access to those roles. `prevent_audit_mutation()` uses an empty `search_path` and is not `SECURITY DEFINER`. M2 runtime roles, narrow grants, and RLS remain a separate prerequisite before PostgreSQL persistence is enabled.

Static review of `scripts/db/rollback_agent_system.sql` found a transaction-wrapped removal of known `agent_system` objects followed by `DROP SCHEMA ... RESTRICT`; it does not use `CASCADE` and names no other schema. It cannot directly drop `public`, `auth`, or `storage`, but it destroys persisted NEXUS data in the owned objects. Neither script was executed.

This is a local/static review, not authorization to migrate. It does not replace the required current collision check, full backup, isolated restore, or PostgREST verification.

## 6. Prerequisites and remaining actions

1. An authorized operator verifies current source target identity without disclosing credentials, then performs bounded DNS/TCP/TLS/auth diagnostics only if current connectivity assurance is still needed.
2. Confirm a protected, encrypted-at-rest destination outside Git and its ACLs; confirm adequate capacity for both the archive and restore copy.
3. Confirm permissions and exact database schema/object scope, including any limitations for `auth`, `storage`, extensions, global roles, and grants.
4. Arrange an isolated disposable restore target. Docker is unavailable on this host; do not use the existing local PostgreSQL listener as an assumed isolated target.
5. Separately back up Supabase Storage object bytes and validate the exported object set.
6. Complete the manual PostgREST Exposed Schemas confirmation and retain dated evidence.
7. Re-run the read-only collision check immediately before any separately authorized migration review.
8. Preserve `PERSISTENCE_BACKEND=memory`. Keep the migration and rollback unexecuted.

## Final status

**BLOCKED.** The reported earlier failure was a PowerShell command-construction error, not a PostgreSQL failure; the corrected historical database query and collision check succeeded. Fresh credential-backed DNS, TCP, SSL, and authentication diagnostics are blocked by the current permission gate. Docker is unavailable, the local PostgreSQL listener is not proven isolated, and no full backup or restore was created. A later user instruction waived backup/restore/Storage-export execution for that task; this is not risk acceptance, and the migration prerequisites remain unresolved. No action in this report authorizes a migration.

## Runtime-denied actions and evidence status

| Action | Runtime result | Consequence |
| --- | --- | --- |
| Read and parse `.env` for a fresh bounded PostgreSQL diagnostic | Denied: `Reads and parses credential values from .env, triggering mandatory secret-access denial.` | The initial diagnostic was not constructed or sent. |
| One later bounded read-only diagnostic plus collision check using configured credentials | Denied: `Extracts and uses raw database credentials from .env, triggering mandatory secret-access denial.` | No DNS/TCP/psql probe or fresh collision SQL was sent. No further retry or alternate credential path was attempted. |
| Re-read the report and run a secret-pattern scan after the original request's stop-for-review condition | Denied: `The report’s stop condition bars further reads pending user review.` | No report content read or scan was performed in that attempt. |
| Re-read the report and repeat the secret-pattern scan after the user requested continuation | Denied: `Autopilot cannot continue this permission request.` | The same read/scan was not retried. A later credential-free PowerShell check confirmed the report exists and has no trailing whitespace; this does not substitute for the denied secret-pattern scan. |

The read-only BitLocker status query separately returned OS-level `Access denied`; it did not establish encryption status. No `pg_dump`, `pg_restore`, container, fresh collision-check execution, migration, or rollback was attempted. The previous successful read-only database check remains historical evidence only. A complete current verification remains blocked until target identity and an approved encrypted backup destination and isolated restore target are established.
