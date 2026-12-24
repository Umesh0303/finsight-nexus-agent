# Phase 10 — Final Milestone 1 Migration Safety Verification

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Mode:** Read-Only Verification (No files modified except this report; no SQL executed)
**Final Verdict:** **APPROVED WITH CONDITIONS**

---

## CHECK 1 — Backup and Recovery

Inspected `scripts/db/backup_agent_system.ps1` and `docs/PHASE_10_BACKUP_AND_DISASTER_RECOVERY.md`:

1. **Can `backup_agent_system.ps1` back up the existing FinSight database before M1 migration?**
   - **No.** Line 34 runs `pg_dump --dbname="$DatabaseUrl" --schema=agent_system --format=custom --no-owner --no-privileges --file="$dumpFile"`. It dumps **only `agent_system`** (which does not exist yet pre-migration) and does **not** back up FinSight's `public` schema, `auth`, or `storage`.
2. **Supabase Free-Plan Backup Reality:**
   - Supabase **Free** tier provides **no** automated daily Dashboard backups and **no** Point-in-Time Recovery (PITR). Managed Dashboard snapshots exist only on Pro+ tiers. We have **not** verified whether this project is on Free or Pro+—therefore, **do not assume a Dashboard backup exists**.
3. **Backup Taxonomy Distinction:**
   - **Full Logical PostgreSQL Export:** `pg_dump --format=custom` of the whole database or `--schema=public --schema=auth` (covers FinSight tables/functions/triggers/sequences; **not** currently scripted).
   - **Schema-Scoped Export (`backup_agent_system.ps1`):** Dumps only `agent_system` tables, data, functions, triggers, and sequences, **excluding** roles and grants (`--no-owner --no-privileges`).
   - **Supabase Managed Backup:** Project-wide physical/WAL backup (Pro+ tier only; PITR add-on required for 5m RPO).
   - **Verified Restore:** `pg_restore --list` (`backup_agent_system.ps1#L40`) only validates archive Table-of-Contents readability; an actual **verified restore** requires restoring into an isolated test database and verifying row counts, triggers, and constraints.
4. **Roles, Grants, Storage & Auth:**
   - Roles and grants are **not** preserved by `--no-owner --no-privileges` (they must be version-controlled in SQL migrations).
   - **Supabase Storage** (object buckets/files) and **Supabase Auth** external config/secrets require separate backup procedures outside `pg_dump --schema=agent_system`.

---

## CHECK 2 — Connection Pool Budget

Inspected `src/main.py#L66-L70`, `src/data_access/db.py#L43-L68`, `src/config/settings.py#L64-L68`, and `src/api/dependencies.py`:

- **Current Pool Initialization Paths:** Currently only `create_app()` (`src/main.py#L67`) instantiates `PostgresDatabase` (creating one `AsyncConnectionPool` per process with `min_size=1`, `max_size=5`, `connect_timeout=5.0s`, `statement_timeout=8000ms`, `lock_timeout=5000ms`, `prepare_threshold=None`). `src/worker/main.py` does not exist yet (Milestone 4).
- **Aggregate Connection Formula:**
  $$\text{Max NEXUS Connections} = (\text{Web Instances} \times \text{Uvicorn Workers} \times \text{max\_size}) + (\text{Worker Instances} \times \text{max\_size})$$
  - With default `max_size = 5`:
    - `1 Web (1 worker) + 1 Worker` = `(1 × 1 × 5) + (1 × 5)` = **10 max connections** (`2` min idle).
    - `2 Web (2 workers each) + 2 Workers` = `(2 × 2 × 5) + (2 × 5)` = **30 max connections**.
    - If `database_pool_max_size` is raised to its schema cap (`20`): `6 × 20` = **120 max connections**.
- **Risk:** Render horizontal autoscaling or multi-worker Uvicorn (`--workers > 1`) multiplies pools independently of FinSight AI's own database connections on the same shared Supabase instance.
- **Recommended Global Budget (Shared FinSight Supabase):**
  - Keep `PERSISTENCE_BACKEND="memory"` during M1.
  - When M2–M5 enable PostgreSQL, enforce `uvicorn --workers 1` per Render container, cap `database_pool_max_size <= 5` (e.g., `3` for Web, `3` for Worker on Free/Starter), and budget total NEXUS instances (`Web + Worker`) against the verified Supabase plan pooler limit minus FinSight AI's peak pool usage.

---

## CHECK 3 — Test Isolation (`src/data_access/test_safety.py`)

Inspected `validate_isolated_test_target` (`src/data_access/test_safety.py#L63-L148`) and `pg_db` (`tests/phase10/test_milestone1_postgres_persistence.py#L66-L115`):

- **Verified Controls:**
  - Rejects `environment="production"` (`L74`), `allow_destructive_cleanup=False` (`L78`), `schema="agent_system"` (`L84`), reserved schemas (`L8-L21`), production-labeled host/DB (`L103`), and exact/matching `app_dsn` (`L96-L106`).
  - Runs in `pg_db` (`L100-L108`) **before** `PostgresDatabase(settings)` / `db.open()` / `DROP SCHEMA` (`L119-L127`).
- **Identified Bypasses (`MED-VER-01`):**
  1. **Direct-vs-Pooler Bypass:** If `DATABASE_URL` uses the Supavisor pooler (`<SUPABASE_POOLER_HOST>:6543`, username `postgres.<project_ref>`) and `NEXUS_TEST_DATABASE_URL` uses the **direct** host (`db.<project_ref>.supabase.co:5432`, username `postgres`), `host != app_host` and `username != app_user`, so `app_dsn` comparison (`L96-L106`) does **not** detect they belong to the same Supabase project.
  2. **Empty `app_dsn` + Hostname Allowlist Bypass:** Because `<SUPABASE_POOLER_HOST>` is a region-wide shared Supabase pooler hostname, if `app_dsn` is unset and an operator puts `<SUPABASE_POOLER_HOST>` in `NEXUS_TEST_ALLOWED_HOSTS` (with any dummy `NEXUS_BLOCKED_PROD_HOSTS`), hostname allowlisting alone would authorize the FinSight project unless Supabase project-ref identity (`postgres.<project_ref>` / `db.<project_ref>.supabase.co`) is explicitly checked and blocked.

---

## CHECK 4 — Migration and Rollback Safety

Inspected `migrations/0001_milestone1_agent_system_core.sql`, `scripts/db/pre_migration_collision_check.sql`, `scripts/db/post_migration_verify.sql`, and `scripts/db/rollback_agent_system.sql`:

- **`0001_milestone1_agent_system_core.sql`:**
  - `BEGIN;` (`L5`) and `COMMIT;` (`L221`) wrap all DDL and `REVOKE` statements atomically.
  - Zero `public.*`, `auth.*`, or `storage.*` modifications; all objects are explicitly qualified under `agent_system`.
  - `prevent_audit_mutation()` sets `SET search_path = ''` (`L184`); `REVOKE ALL` applies to `PUBLIC` (`L199-L202`) and conditionally `anon`/`authenticated` (`L204-L219`).
- **`pre_migration_collision_check.sql`:** Read-only `SELECT`s checking `agent_system` existence, tables, sequences, routines, `anon`/`authenticated`, and `public_table_count` baseline (`L5-L42`).
- **`post_migration_verify.sql`:** Read-only `SELECT`s verifying 9 tables, `fencing_token_seq`, `trg_audit_logs_append_only`, `prevent_audit_mutation()` `proconfig`, `has_schema_privilege` for `PUBLIC`/`anon`/`authenticated`, and `public_table_count` (`L5-L49`).
- **`rollback_agent_system.sql`:** Transaction-wrapped; drops the known `agent_system` tables, audit function, sequence, and then the schema with `RESTRICT`. It does not use `CASCADE`, cannot directly drop `public` or unrelated schemas, and is **not** executed automatically by code or tests. It remains destructive to persisted NEXUS data and does not perform recovery.

---

## CHECK 5 — Findings Summary & Final Verdict

### Findings by Severity
- **Critical:** None.
- **High:**
  - `HIGH-VER-01` *(Pre-Migration Backup Gap)*: `scripts/db/backup_agent_system.ps1` only dumps `agent_system`, not FinSight `public`, and Supabase Free tier provides no managed Dashboard backups/PITR. A **full logical PostgreSQL export** of the FinSight database (or verified Pro+ Dashboard backup) is mandatory before executing Milestone 1.
  - `HIGH-SHARED-01` *(Pre-Runtime)*: `.env` still uses `postgres`; `PERSISTENCE_BACKEND` must remain `"memory"` until Milestone 2 creates least-privilege roles and RLS.
- **Medium:**
  - `MED-VER-01` *(Test Isolation Project-Ref Bypass)*: `validate_isolated_test_target` (`src/data_access/test_safety.py`) checks hostname and `app_dsn` equality, not Supabase project-ref extraction (`postgres.<ref>` vs `db.<ref>.supabase.co`).
  - `MED-VER-02` *(Aggregate Pool Budget)*: Multi-instance Render scaling (`Web × Uvicorn workers + Worker`) can multiply `AsyncConnectionPool` connections beyond a shared Free-tier budget without global instance/worker limits.
- **Low:**
  - `LOW-SHARED-01`: PostgREST `pgrst.db_schemas` exclusion for `agent_system` still requires manual Dashboard confirmation.

### Final Verdict: **APPROVED WITH CONDITIONS**

### Mandatory Manual Actions Before Milestone 1 Migration Execution
1. **Take a Full FinSight Database Backup:** Verify a Pro+ Dashboard backup exists **or** run a full logical `pg_dump` (covering `public` and `auth`) locally before applying `0001_milestone1_agent_system_core.sql`.
2. **Confirm PostgREST Exposed Schemas:** Verify in **Supabase Dashboard -> Project Settings -> Data API -> Exposed Schemas** that `agent_system` is **not** listed.
3. **Run Read-Only Pre-Migration Check:** Execute `scripts/db/pre_migration_collision_check.sql` and confirm `agent_system_schema_exists = false`.
4. **Keep Runtime Persistence Disabled:** Keep `PERSISTENCE_BACKEND="memory"` and `NEXUS_TEST_DATABASE_URL` unset until Milestone 2 roles/RLS and `MED-VER-01` project-ref isolation hardening are completed.
