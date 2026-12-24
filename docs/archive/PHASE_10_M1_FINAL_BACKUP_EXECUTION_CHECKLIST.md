# Phase 10 M1 Final Backup Execution Checklist

**Prepared:** 2026-12-14
**Purpose:** Credential-free handoff for an authorized operator to complete M1 backup, isolated restore, and remaining manual evidence.
**Status:** Preparation only. Backup, restore, and Storage-export operations were waived by the user for this task and were not performed. The waiver is not risk acceptance or migration authorization; these remain open pre-migration conditions. No database connection, dump, restore, container, migration, or configuration change was made.

## 1. Files inspected and scope

Inspected for this checklist:

- `scripts/db/backup_agent_system.ps1`
- `docs/PHASE_10_M1_BACKUP_CONNECTIVITY_BLOCKER_REPORT.md`
- `docs/PHASE_10_M1_FINAL_MANUAL_GATE_EVIDENCE.md`

The collision SQL was reviewed in the earlier Phase 10 verification and is referenced as historical evidence here; it was not re-read or executed for this checklist. `scripts/db` contains no dedicated restore script. No `.env` file or credential value was read.

### Existing backup script is not suitable for the full pre-M1 backup

`backup_agent_system.ps1` is deliberately schema-scoped to `agent_system`; it does not back up FinSight’s full database. In addition:

- Its `DatabaseUrl` is a mandatory script parameter, which risks exposing a secret-bearing URI in command history/process arguments.
- Its default output directory is `backups` relative to the current directory and can be inside the Git repository.
- Its timestamp has one-second resolution and it does not refuse an existing output filename.
- It uses `--no-owner --no-privileges`, so the archive omits ownership and ACLs.
- `pg_restore --list` checks that the archive table of contents can be read; it is not a restore test.
- It does not establish encryption at rest, create a checksum, assess Supabase-managed schema access, or back up Storage object bytes.

Do not use this script for the full pre-M1 backup. A future script change is outside this checklist’s scope.

## 2. Authorized operator: preflight and protected connection

Do not start until each item is checked:

- [ ] Confirm the exact intended Supabase project and database with the project owner using the approved credential store. Do not copy credentials from `.env`.
- [ ] Configure a PostgreSQL service entry outside the repository, such as a named `pg_service.conf` service `nexus-m1-source`. Put only non-secret connection settings in that file; use a separately protected password file or approved secret provider.
- [ ] Configure TLS as required (`sslmode=require`) and a bounded connection timeout (for example, 10 seconds). Do not put a password or full connection URI in a command, transcript, log, report, or shell history.
- [ ] Record the source PostgreSQL server version and client `pg_dump`/`pg_restore` versions. Confirm `pg_dump` supports the source server version and the proposed restore major version is not older than the source.
- [ ] Confirm with the database administrator that the source role can read definitions and data for every intended schema/table/sequence. Do not assume Supabase-managed `auth` or `storage` objects are dumpable.
- [ ] Select an approved backup destination outside the repository. Verify encryption at rest, filesystem ACLs, available capacity for both the archive and restore copy, and that the destination is not shared or synchronized to an unapproved service.
- [ ] Choose a unique, timestamped archive name and verify the path does not already exist. Refuse to overwrite any existing archive.
- [ ] Agree the backup scope and explicit exclusions before the operation. Capture errors/warnings privately in the approved protected evidence location and sanitize them before reporting.

Historical evidence records a successful connection to PostgreSQL 17.11 and a successful collision check. That is not a fresh target verification or current backup authorization.

## 3. Full logical database dump (future operator action only)

Use the full database name through the external PostgreSQL service entry and do **not** pass a `--schema`/`-n` filter. A credential-free command pattern is:

```powershell
$ErrorActionPreference = 'Stop'
$env:PGSSLMODE = 'require'
$env:PGCONNECT_TIMEOUT = '10'
$backupDir = '<approved-encrypted-path-outside-repository>'
$dumpFile = Join-Path $backupDir ('finsight_pre_m1_{0}_{1}.dump' -f (Get-Date -Format 'yyyyMMdd_HHmmss'), [guid]::NewGuid().ToString('N'))
if (Test-Path -LiteralPath $dumpFile) { throw 'Refusing to overwrite an existing backup' }
pg_dump --dbname='service=nexus-m1-source' --format=custom --file="$dumpFile"
if ($LASTEXITCODE -ne 0) { throw 'pg_dump failed; stop and retain sanitized diagnostics securely' }
```

This is an example for an authorized operator and was **not run**. Use an externally configured service/password mechanism; do not define a password or full DSN in this command. Do not add `--no-owner` or `--no-privileges` to the archival dump unless the DBA approves that scope change. A database-level `pg_dump` does not include cluster-global roles, role passwords, server configuration, Supabase project settings, external secrets, or Storage object bytes.

### Scope and exclusions to record

- [ ] Record every schema shown in the archive contents, including whether the intended application schemas and accessible `public`, `auth`, and `storage` metadata are present.
- [ ] Treat “full logical dump” as all database objects/data that PostgreSQL `pg_dump` can dump for this database and role, not server system catalogs or cluster-global roles.
- [ ] Record inaccessible, omitted, or service-managed schemas and the exact sanitized reason. `pg_dump` can fail or lack permission for managed objects; successful catalog visibility does not prove that table data can be dumped.
- [ ] Record extension names/versions and identify any Supabase-managed dependencies that cannot be reproduced on the restore target.
- [ ] Record that Storage metadata and the actual Storage objects are separate: the database dump never proves that object bytes are backed up.
- [ ] State explicitly that cluster-global roles/grants are outside ordinary `pg_dump`; any separate role/grant export requires DBA approval and protected handling.

## 4. Archive integrity, contents, and evidence

After an authorized dump exits successfully:

- [ ] Confirm the archive exists at the approved path, is non-empty, and has the expected custom format.
- [ ] Run `pg_restore --list <archive>` against that archive; require exit code zero. Save its listing only to a protected location, inspect schema and object entries, and record the included/excluded schema summary. A readable listing is not a restore test.
- [ ] Calculate SHA-256 using `Get-FileHash -Algorithm SHA256 -LiteralPath <archive>`. Record the hash, archive size in bytes, UTC creation time, source server version, client tool versions, format, and protected storage location in the evidence report.
- [ ] Verify `pg_dump`, `pg_restore --list`, and checksum commands all succeeded. Record sanitized warnings/errors; do not silently treat a partial or failed dump as complete.
- [ ] Preserve the archive outside Git. Do not commit, push, upload, email, or place it in a repository or unapproved synchronized folder.
- [ ] Verify the archive remains on an approved encrypted-at-rest volume with restrictive ACLs. If encryption cannot be confirmed, stop and do not create the dump there.

## 5. Separate Supabase Storage object export

Historical read-only evidence counted 4 buckets and 16 object-metadata rows on 2026-12-14; this is a dated observation, not a current inventory. Actual object files were not verified as backed up.

- [ ] Project owner authorizes a separate bucket-object export using the supported authenticated Storage interface and approved secret manager. Do not use database credentials, expose service keys, or print access tokens.
- [ ] Re-enumerate every bucket and object using pagination and account for versioning/metadata where enabled.
- [ ] Export the object bytes and required metadata to an approved encrypted destination outside Git.
- [ ] Create a manifest with bucket/key, byte size, and cryptographic checksum; verify exported counts and checksums against a fresh source listing without displaying object contents or customer data.
- [ ] Record access failures, excluded buckets/objects, and the fact that the database dump contains metadata only.

Until this separate procedure is complete and verified, Storage object recovery is not covered.

## 6. Restore target approval and isolated restore

### Existing local PostgreSQL 18 instance

Historical local inspection found a running PostgreSQL 18 service and an open local port 5432, but did not prove that the service is isolated, disposable, or safe for restore. BitLocker status returned `Access denied`; encryption at rest was not confirmed. Do **not** use the existing service for restore based on those observations.

The project owner/host administrator must establish and document all of the following before approving that instance:

- [ ] Identify the exact service executable, service account, cluster/data directory, configuration files, listening addresses, and existing workload ownership without opening or exposing credentials.
- [ ] Prove the instance is dedicated to this disposable restore, not shared with FinSight, NEXUS, another application, or any production database. A new database name in an unverified shared cluster is insufficient isolation; prefer a separately isolated PostgreSQL cluster/instance.
- [ ] Bind access to loopback only, verify firewall/network controls prevent remote clients, and ensure the restore process has no source-project connection details or production credentials.
- [ ] Create a unique, dedicated database and separate disposable data directory/volume. Confirm both paths are new and cannot overlap the existing PostgreSQL data directory.
- [ ] Verify the volume is encrypted at rest, its ACLs are restrictive, and free capacity covers the archive, restored data, indexes, and overhead.
- [ ] Confirm the PostgreSQL 18 target and required extension versions are compatible with the source archive. A newer major version is not by itself proof that every extension or Supabase-managed object will restore.
- [ ] Verify the target identity with a read-only local identity query immediately before restore. The expected host must be loopback and the database must be the dedicated restore database.
- [ ] Use a local-only service entry and a new empty database. Restore with errors treated as fatal; do not use `--clean` or `--if-exists`.
- [ ] For disposable structural validation, a DBA may use `pg_restore --exit-on-error --no-owner --no-acl --dbname=service=nexus-m1-restore <archive>`. The target service must be separately configured and verified; no production credential belongs in it.

### Restore verification and cleanup boundary

- [ ] Record target PostgreSQL version, database identity, isolation controls, and the archive SHA-256 used for this restore.
- [ ] Require successful `pg_restore` exit status; review warnings and errors.
- [ ] Verify restored schemas/tables and representative row counts without printing customer rows or sensitive values.
- [ ] Verify constraints, indexes, sequences and sequence state, functions, triggers, and extension dependencies. Confirm restored objects can be queried.
- [ ] Compare source/archive/restore metadata where possible and record limitations, including roles/ACLs skipped for the local validation restore.
- [ ] Cleanup only the exact disposable database, service/cluster, and data directory created for this restore, after evidence capture and owner approval. Reconfirm each path/name is the temporary target before removal. Never remove the existing PostgreSQL service/data directory or use broad recursive cleanup.

If any target identity, isolation, encryption, or compatibility check fails, stop without restoring. Do not improvise with the existing service or any live/shared database.

## 7. Manual Supabase Dashboard evidence: PostgREST

Requires a project owner or authorized Dashboard user; no setting is to be changed.

- [ ] Open the intended Supabase project and navigate to **Project Settings → API / Data API → Exposed Schemas**.
- [ ] Verify `agent_system` is absent from the exposed-schema list.
- [ ] Capture a dated screenshot or equivalent verifiable dashboard evidence showing the project context and schema list. Avoid exposing keys, tokens, unrelated projects, or sensitive account information.
- [ ] Store the evidence in an approved restricted audit-evidence location outside Git and record its path/date in the gate report.
- [ ] If the schema is listed or project identity is unclear, stop and escalate; do not modify configuration as part of this verification.

Current status remains **NOT VERIFIED**; the prior browser attempt reached the Dashboard sign-in page.

## 8. Consolidated M1 approval conditions

| Condition | Current status | Evidence required to close |
| --- | --- | --- |
| Full logical source backup | **BLOCKED** | Authorized target/scope; verified encrypted destination; successful unrestricted-schema custom-format dump |
| Backup archive integrity and SHA-256 | **NOT VERIFIED** | Successful `pg_restore --list`, archive contents/schema inventory, file size, checksum, UTC time, and tool/server versions |
| Supabase-managed schema/extension limitations | **NOT VERIFIED** | Dump warnings, included/excluded schemas, access review, and restore dependency assessment |
| Isolated restore | **BLOCKED** | Approved isolated target identity/network/storage; successful restore and object validation |
| Storage object bytes | **REQUIRES OWNER ACTION** | Separate authenticated object export and manifest/count/checksum verification |
| PostgREST exposed schemas | **REQUIRES OWNER ACTION** | Dated evidence that `agent_system` is absent from the intended project |
| Pre-migration collision check | **HISTORICAL ONLY** | Fresh target-verified read-only run immediately before any separately approved migration |
| Migration/rollback static review | **REVIEWED, NOT AUTHORIZED** | Migration is scoped to `agent_system`; rollback drops known owned objects and ends with `RESTRICT`, but destroys NEXUS data |
| M2 runtime roles, grants, RLS, and identity propagation | **BLOCKED** | Separate implementation, security review, and approval before any PostgreSQL runtime enablement |
| Persistence safety default | **MUST REMAIN** | Keep `PERSISTENCE_BACKEND=memory`; do not set `NEXUS_TEST_DATABASE_URL` |
| Shared-project risk acknowledgment and migration approval | **REQUIRES OWNER ACTION** | Explicit acknowledgment and separate approval naming the exact migration and target |

This checklist is not migration authorization and does not approve M2 database-dependent work. Do not execute the M1 migration or rollback based on completion of this checklist alone.

## 9. Files and execution record

Files inspected:

- `scripts/db/backup_agent_system.ps1`
- `docs/PHASE_10_M1_BACKUP_CONNECTIVITY_BLOCKER_REPORT.md`
- `docs/PHASE_10_M1_FINAL_MANUAL_GATE_EVIDENCE.md`
- `scripts/db/pre_migration_collision_check.sql` was inspected in the earlier verification; re-reading it for this task was denied to avoid repeating the collision investigation.

No restore-specific script was found under `scripts/db`. No `.env` file was read. No database command, backup, restore, migration, rollback, Dashboard change, Docker operation, or application configuration change was performed. This checklist is preparation guidance, not backup evidence or authorization.

## 10. Security concerns

- The existing schema-scoped script takes a database URI as a command parameter; if it contains a password, command history or process inspection may expose it.
- Its default output directory may be inside the repository, and it does not enforce encryption, ACLs, unique non-overwriting names, or a full database scope.
- Storage object bytes, Supabase-managed service configuration, secrets, and global roles are not covered by an ordinary database dump.
- The existing local PostgreSQL 18 service is listening locally, but its isolation, data directory, workload ownership, network policy, and at-rest encryption are not verified. A separate disposable cluster/target is required unless the administrator proves all isolation criteria.
- A successful archive listing or a historical collision check alone does not establish recoverability or authorize migration.
