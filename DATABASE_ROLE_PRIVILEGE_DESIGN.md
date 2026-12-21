# Database Role & Privilege Design — NEXUS Phase 15

**Status:** **BLOCKED BY MISSING EXTERNAL APPROVAL & MISSING `public` RLS POLICIES** (`nexus_api_role` and `nexus_worker_role` do not currently exist in Supabase; only `anon`, `authenticated`, `service_role` exist).

---

## 1. Non-Negotiable Security Rules

- **NEVER** use `service_role` (`BYPASSRLS = true`).
- **NEVER** grant `SUPERUSER`, `BYPASSRLS`, `CREATEDB`, `CREATEROLE`, or `INHERIT`.
- **NEVER** grant `INSERT`, `UPDATE`, `DELETE`, or `TRUNCATE` on `public.*` tables.
- **NEVER** leave `PUBLIC` `EXECUTE` or `USAGE` on `agent_system` objects.

---

## 2. Required Roles, Grants & RLS Prerequisites

1. **Runtime Roles (`0002`):** `nexus_api_role` and `nexus_worker_role` (`NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`).
2. **Schema & Table Grants (`SELECT`-only on `public`):**
   - `GRANT USAGE ON SCHEMA public TO nexus_api_role, nexus_worker_role;`
   - `GRANT SELECT ON public.customers, public.accounts, public.transactions, public.fraud_alerts, public.merchants TO nexus_api_role, nexus_worker_role;`
3. **Mandatory `public` RLS Policies (Currently Missing — 0 Policies Exist):**
   - Separate reviewed RLS migration required on `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`:
     - Customer self-service (if enabled): `customer_id = (SELECT p.customer_id FROM public.profiles p WHERE p.id = auth.uid() AND public.is_active_user())`
     - Admin (`public.is_admin()`): authorized `SELECT`.
     - Risk Analyst: authorized `SELECT` on `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants`.
     - Business Analyst: authorized `SELECT` on `customers`, `accounts`, `transactions`, `merchants` (**NO `fraud_alerts` access**).
4. **Function Privileges (`0003`):** `SECURITY INVOKER`, `SET search_path = ''`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE` only to `nexus_api_role, nexus_worker_role`.
