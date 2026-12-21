# Phase 16.5 — Supabase Read-Only Privilege Audit Execution Guide

**Purpose:** Safely inspect live FinSight Supabase table privileges, column privileges, role memberships, RLS policies, triggers, and helper functions **without modifying any database object** and **without sharing secrets or credentials**.

---

## Current Audit Status
- **Query 1 (`table_privileges`) — RECEIVED:** Confirmed `anon` and `authenticated` currently hold `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `SELECT`, `REFERENCES`, and `TRIGGER` on all 5 target tables (`customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`).
- **`public.is_active_user()` & `public.is_admin()` — RECEIVED:** Confirmed both are `STABLE SECURITY DEFINER`, `SET search_path TO 'public', 'pg_temp'`, and fail closed (`RETURN false`) when `auth.uid() IS NULL` or on exception.
- **Queries 2–8 — PENDING:** Still required before any ACL reconciliation or migration can be approved.

---

## Step-by-Step Owner Execution Workflow

1. **Open the FinSight Supabase Project** → **SQL Editor** → **New query**.
2. **Load [PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql).**
3. **Run Remaining Queries 2–8 One Block at a Time** (`column_privileges`, `pg_auth_members`, `pg_class`, `pg_policies`, `triggers`, `pg_proc`).
4. **Save Output Securely** (metadata only; never share passwords, tokens, or `service_role` keys).
5. **Assess Existing Application Dependencies:**
   - Because Query 1 shows `anon` and `authenticated` hold `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, and `TRIGGER`, `PHASE16_RLS_MIGRATION_DRAFT.sql` Preflight 1 **will abort** as designed.
   - Verify whether any FinSight frontend or PostgREST client flow relies on `authenticated` writes, `REFERENCES`, or `TRIGGER` on the 5 tables.
6. **Reconcile ACLs Only After Explicit Owner Approval:**
   - Once Queries 2–8 confirm no FinSight client dependency will break, the owner reviews and runs [PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql) (which preserves `public.profiles` untouched), and **only then** can `PHASE16_RLS_MIGRATION_DRAFT.sql` be reviewed for execution.
