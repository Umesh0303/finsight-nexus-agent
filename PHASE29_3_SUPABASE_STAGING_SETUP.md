# Phase 29.3 — Supabase Staging Setup Instructions

**Purpose:** Guide a human operator through creating a dedicated, isolated Supabase staging project for FinSight AI — NEXUS Agent without touching the production project (`ncfzjltffljconwihvpk`, region `ap-south-1`).

> [!CAUTION]
> **Never reuse production credentials, service-role keys, or the production project reference (`ncfzjltffljconwihvpk`) in staging.** Do not paste secrets or full DSNs into chat, issues, or reports.

---

## 1. Create a Separate Supabase Staging Project

1. Sign in to the [Supabase Dashboard](https://supabase.com/dashboard).
2. Click **New Project** inside your organization.
3. Name it clearly (e.g., `finsight-nexus-staging`).
4. Select the **Region** matching your target deployment (recommended: **Mumbai (`ap-south-1`)** to match production topology).
5. Generate and store a **new, unique database password** in your password manager (never reuse the production password).
6. Wait for project provisioning to complete.

## 2. Obtain the Staging Project Reference

1. Open **Project Settings → General** in the new staging project.
2. Copy the **Reference ID** (e.g., `<your-staging-ref>`).
3. Verify it is **not** `ncfzjltffljconwihvpk` (production).

## 3. Obtain Staging Database Connection Information

1. Open **Project Settings → Database** (or **Connect**).
2. Copy the **Session / Transaction Pooler** or **Direct** PostgreSQL URI template.
3. Create dedicated non-privileged staging login roles (`nexus_api_login`, `nexus_worker_login`) during the Milestone 2/foundation setup on staging (with `NOSUPERUSER`, `NOBYPASSRLS`, inheriting `nexus_api_role` and `nexus_worker_role` respectively), using **staging-only passwords**.
4. Construct separate staging DSNs:
   - `STAGING_DATABASE_URL` → connects as `nexus_api_login`
   - `STAGING_WORKER_DATABASE_URL` → connects as `nexus_worker_login`

## 4. Configure Staging Environment Variables Locally

1. Copy `.env.example` to `.env` (or a dedicated untracked `.env.staging.local` file — never commit either).
2. Set only staging placeholders/values in your local environment:
   ```text
   STAGING_ENVIRONMENT=staging
   STAGING_PROJECT_REF=<your-staging-project-ref>
   STAGING_ALLOWED_DB_NAME=postgres
   STAGING_DATABASE_URL=postgresql://nexus_api_login.<ref>:<staging_api_pw>@...
   STAGING_WORKER_DATABASE_URL=postgresql://nexus_worker_login.<ref>:<staging_worker_pw>@...
   ```
3. Verify `.gitignore` excludes `.env` and `.env.*` (while preserving `.env.example`).

## 5. Verify Staging Separation from Production

- Confirm `STAGING_PROJECT_REF != ncfzjltffljconwihvpk`.
- Confirm `STAGING_DATABASE_URL` and `STAGING_WORKER_DATABASE_URL` use distinct login identities and do not reference production hosts or project refs.

## 6. Confirm Backups / PITR Availability

1. Open **Database → Backups** in the staging Supabase Dashboard.
2. Confirm whether daily backups or Point-in-Time Recovery (PITR) are active, or take a manual pre-migration export/snapshot before running migrations.

## 7. Verify Staging Database Connectivity Safely

Run the read-only verification script locally (never executes DDL/DML or migrations):

```powershell
.\.venv\Scripts\python.exe scripts\phase29_3_verify_staging_connection.py
```

The script validates `STAGING_ENVIRONMENT`, `STAGING_PROJECT_REF`, `STAGING_ALLOWED_DB_NAME`, and `STAGING_DATABASE_URL`, rejects `ncfzjltffljconwihvpk`, runs `SELECT current_database(), current_user, session_user, version()`, and prints redacted status without exposing the DSN.
