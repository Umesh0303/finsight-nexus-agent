# Phase 10 Owner Approval Gate

**Current state:** **WAITING FOR PROJECT OWNER - NO MIGRATION OR DEPLOYMENT AUTHORIZED**

The shared Supabase project contains FinSight live and development workloads.
Schema separation does not isolate resource consumption or project-wide
backup/PITR impact. A restore may affect both FinSight and NEXUS data.
Technical review does not constitute owner approval.

The required M1 backup/restore, Storage, Dashboard, and fresh collision
evidence has not been supplied. A user instruction waived performing backup,
restore, Storage-export, credentialed database, and infrastructure operations
for this task. Those operations were not performed. This is a task-scope waiver
only; it is not risk acceptance, evidence, or migration authorization. The
shared-project recovery risk remains, and the gate remains blocked.

## Required M1 evidence before migration review

- [ ] Authorized operator creates a full logical database backup outside Git
      using protected credentials and a verified encrypted-at-rest destination.
- [ ] Record tool/server versions, creation time, format, size, included and
      excluded schemas, and why any exclusions are necessary.
- [ ] Verify archive readability/listing and SHA-256 checksum.
- [ ] Restore only to a proven isolated, disposable PostgreSQL target; record
      identity, isolation, schema/table/row/constraint/sequence/function checks,
      warnings, and queryability.
- [ ] Separately export actual Supabase Storage object bytes and verify a
      manifest/count/checksum; the database dump alone is insufficient.
- [ ] Project owner or authorized operator captures dated Dashboard evidence
      that `agent_system` is absent from PostgREST Exposed Schemas.
- [ ] Immediately before migration review, authorized operator verifies the
      intended project identity and executes only the reviewed read-only
      collision check; stop on any conflict.
- [ ] Review the migration change inventory, grants, rollback impact, and
      recovery procedure against the current project state.

The user-directed waiver does not remove these pre-migration conditions.
Backup, restore, Storage, Dashboard, and fresh collision evidence remain
unverified and must be completed by an authorized operator before migration
review.

## Separate explicit authorization required

After the evidence above is complete, the owner must explicitly acknowledge
the shared-project risk and authorize the exact operation, target project,
change window, and rollback/recovery plan. That authorization must be a
separate decision; this document and any technical pass do not supply it.

No authorization is provided here to:

- execute `0001_milestone1_agent_system_core.sql` or its rollback;
- create or modify any shared Supabase object;
- enable PostgreSQL persistence or alter `PERSISTENCE_BACKEND=memory`;
- begin database-dependent M2 work;
- create infrastructure, provision paid services, or deploy.

## Additional release approval gates

Production approval also requires signed M1-M8 exit evidence, security and
reliability findings remediation, verified monitoring/alerting and recovery
objectives, an operational owner/runbook, and an explicit production release
approval. Current deployment decision remains **NOT READY FOR CONTROLLED
DEPLOYMENT**.
