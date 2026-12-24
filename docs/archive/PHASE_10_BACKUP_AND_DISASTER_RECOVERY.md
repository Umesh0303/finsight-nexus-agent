# Phase 10 — Backup, Recovery and Disaster Recovery Plan

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Scope:** PostgreSQL backups, PITR, Redis recovery, worker crash recovery, and execution semantics

**Evidence status:** This document is a proposed recovery plan, not evidence
of a completed backup or restore. Backup, restore, and Storage-export work was
waived by the user for a subsequent task and was not performed; the shared
project recovery risk remains unaccepted and is still a pre-migration gate.

---

## 1. PostgreSQL & Redis Backup Strategy

- **Shared Supabase PostgreSQL & Provisional RPO/RTO Targets (`LOW-01`, `ADR-09`):**
  - **Shared-Project Limitation:** Because FinSight AI (`public`) and NEXUS (`agent_system`) share one Supabase PostgreSQL instance, Supabase Dashboard backups and PITR snapshots are **project-wide**. Restoring the Supabase project to an earlier timestamp would roll back **both** FinSight `public` and NEXUS `agent_system`.
  - **Free-Plan Limitation:** Supabase Free tier provides daily backups only (no PITR, `RPO <= 24h`). The **Provisional RPO <= 5m / RTO <= 30m** target requires upgrading to a Supabase tier with PITR enabled before production launch.
  - **Pre-Migration & Schema-Scoped Export Procedure:** Before the initial `agent_system` migration, an authorized operator must complete the approved full logical database backup and project-wide recovery review; a schema-scoped export of `agent_system` cannot substitute for that pre-creation backup. Before later destructive maintenance after the schema exists, take an approved project snapshot and a logical `pg_dump --schema=agent_system --format=custom` export so NEXUS data can be restored independently where supported. Actual Supabase Storage object bytes require a separate authenticated export and verification.
  - **Retention:** `agent_system.audit_logs`, `action_proposals`, `approval_decisions`, `action_executions`, and `verification_records` retained for 7 years; quarterly staging restore drills verify table/RLS integrity before sign-off.
- **Redis:** Treated as **ephemeral coordination state**. No RDB/AOF durability is relied upon for business records; on Redis restart/failover, `RateLimitMiddleware` buckets reset cleanly and in-flight task leases expire and are re-queued by the Worker reconciliation sweep from `agent_system.agent_tasks` (`status IN ('queued', 'running')`).

---

## 2. Execution Semantics & Worker Crash Recovery

| Semantic | Phase 10 Guarantee & Mechanism |
|---|---|
| **At-Least-Once Processing** | Tasks in `agent_system.agent_tasks` with expired worker leases (`task_execution_states.lease_expires_at < now()`) are reclaimed and resumed from LangGraph `AsyncPostgresSaver` checkpoints. |
| **Idempotent Execution** | `action_executions` enforces `UNIQUE(action_id)` and `UNIQUE(idempotency_key)` plus pre-adapter `execution_started` state persistence. |
| **Exactly-Once Business Effect (Limitation)** | **Not claimed for external side effects** if a crash occurs *after* an external API call succeeds but *before* DB commit. Phase 10 remains `MOCK_ADAPTER` only; any crashed in-flight execution (`execution_started` without outcome) transitions to `VERIFICATION_REQUIRED` for human/verifier inspection rather than blind retry. |
| **Verified Completion** | Execution is `COMPLETED` only after `DeterministicVerificationEngine.verify_and_record` commits `VerificationRecord` (`VERIFIED`). |

---

## 3. Disaster Recovery Runbook Summary

1. **Web/Worker Outage:** Render auto-restarts unhealthy containers (`/api/v1/health`); Worker reclaims orphaned leases.
2. **DB Corruption / Accidental Deletion:** Freeze writes (scale Web/Worker to 0), execute Supabase PITR to pre-incident timestamp, verify `audit_logs` integrity, resume services.
