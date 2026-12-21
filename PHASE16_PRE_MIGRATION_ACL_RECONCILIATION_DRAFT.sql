-- NEXUS Phase 16.5 — Separate Owner-Reviewed Pre-Migration ACL Reconciliation Draft
-- STATUS: NO-GO / FOR OWNER REVIEW ONLY — DO NOT EXECUTE WITHOUT COMPLETING QUERIES 2-8.
--
-- Purpose:
--   Live Supabase Query 1 confirmed that `anon` and `authenticated` currently hold
--   default Supabase `ALL` privileges (SELECT, INSERT, UPDATE, DELETE, TRUNCATE,
--   REFERENCES, TRIGGER) on `public.customers`, `public.accounts`, `public.transactions`,
--   `public.fraud_alerts`, and `public.merchants`.
--
--   `PHASE16_RLS_MIGRATION_DRAFT.sql` Preflight 1 intentionally ABORTS when these
--   grants exist so existing FinSight application privileges are never silently revoked.
--
-- Prerequisites BEFORE Owner Approves Running This Script:
--   1. Complete Queries 2–8 of `PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql`
--      (column_privileges, pg_auth_members, pg_class, pg_policies, triggers).
--   2. Confirm FinSight writes occur via backend (`service_role` / `postgres`) and
--      NO FinSight client flow requires `anon` or `authenticated` DML, `REFERENCES`,
--      or `TRIGGER` on these 5 tables.
--   3. Preserves `public.profiles` privileges, triggers, functions, and policies untouched.

BEGIN;

REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.customers FROM PUBLIC, anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.accounts FROM PUBLIC, anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.transactions FROM PUBLIC, anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.fraud_alerts FROM PUBLIC, anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.merchants FROM PUBLIC, anon, authenticated;

REVOKE SELECT ON public.customers FROM PUBLIC, anon;
REVOKE SELECT ON public.accounts FROM PUBLIC, anon;
REVOKE SELECT ON public.transactions FROM PUBLIC, anon;
REVOKE SELECT ON public.fraud_alerts FROM PUBLIC, anon;
REVOKE SELECT ON public.merchants FROM PUBLIC, anon;

COMMIT;
