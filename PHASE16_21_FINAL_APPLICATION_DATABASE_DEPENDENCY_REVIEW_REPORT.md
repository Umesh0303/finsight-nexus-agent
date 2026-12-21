# PHASE 16.21 — Final Application and Database Dependency Review Report

**Date:** 2026-12-20  
**Mode:** Read-only dependency audit  
**Database Dependency Review Status:** **INCOMPLETE** *(Supabase Queries 2–8 of [PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql) remain unavailable).*

---

## 1. Application Dependency Compatibility (Post-Phases 16.16–16.19)

| Application | Protected Financial Tables Used | Auth / Privilege Mechanism | Impact of Planned Phase 16 ACL Reconciliation |
|---|---|---|---|
| **NEXUS FastAPI Backend** | `public.profiles`, `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants` | Verified user JWT + RLS (`supabase_anon_key`), `admin`-only raw gateway (`0003`) | **Compatible** — No dependency on `anon`/`authenticated` DML, `REFERENCES`, or `TRIGGER`. |
| **FinSight Express Backend (`server.ts`)** | `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`, `profiles` | `supabaseAdminClient` (`SUPABASE_SERVICE_ROLE_KEY`), now gated by `requireRole('admin')` / `requireRole('admin', 'business_analyst')` | **Compatible** — Unauthorized roles (`risk_analyst`, `customer`, `unassigned`, non-merchants `business_analyst`) fail closed before DB access; fraud-alert mutations and customer self-service disabled. |
| **FinSight React Frontend (`src/`)** | None directly for the 5 financial tables (`nexusApi.ts` -> NEXUS; `databaseService.ts` -> Express) | `VITE_SUPABASE_ANON_KEY` + verified Supabase user JWT | **Compatible** — No `service_role` in browser; `RISK_FRAUD_ANALYST` excluded from `/app/nexus`. |
| **FinSight RAG API (`fin chatbot`)** | `public.profiles` (`SELECT` only); separate `local_rag_*` tables | Backend `SUPABASE_SERVICE_ROLE_KEY` | **Compatible** — Zero queries against `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`. |

## 2. Outstanding Supabase Database Evidence (Missing)
Only Query 1 (table-level grants showing `anon` and `authenticated` hold `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `SELECT`, `REFERENCES`, `TRIGGER` on all 5 tables) and `is_active_user()` / `is_admin()` definitions have been supplied. **Queries 2–8 remain missing:**
- Query 2: `information_schema.column_privileges`
- Query 3: `pg_roles` and `pg_auth_members` inherited memberships
- Query 4: `pg_class.relrowsecurity` and `relforcerowsecurity`
- Query 5: `pg_policies` existing policy definitions
- Query 6: `public.profiles` policies and ACLs
- Query 7: `information_schema.triggers` on the 5 target tables
- Query 8: `SECURITY DEFINER` function definitions & `EXECUTE` grants

**Conclusion:** Database dependency review is **INCOMPLETE**; remote ACL reconciliation and Phase 16 RLS migration remain **NO-GO** until Queries 2–8 are executed and verified.
