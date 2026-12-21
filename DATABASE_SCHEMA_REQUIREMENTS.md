# Database Schema Requirements (FinSight `public` Schema Evidence Collection)

**Status:** **BLOCKED BY MISSING EXTERNAL INFORMATION** (No FinSight `public` DDL exists in this repository).

## 1. Required `public` Tables

To finalize and approve `migrations/0003_milestone3_readonly_data_gateway.sql`, schema-only evidence is required for the following **seven** `public` tables:

1. `public.profiles`
2. `public.customers`
3. `public.accounts`
4. `public.transactions`
5. `public.fraud_alerts`
6. `public.merchant_metrics`
7. `public.customer_segments`

> **Zero-Data Guarantee:** Every query below inspects only PostgreSQL metadata catalogs (`information_schema` and `pg_catalog`). **No customer records, transaction rows, credentials, passwords, API keys, or personal information are queried.**

---

## 2. How to Run in Supabase SQL Editor

1. Open your **Supabase Dashboard** → **SQL Editor** → **New query**.
2. Paste the script below into the editor.
3. Because Supabase SQL Editor displays only the last result grid when multiple `SELECT` statements run at once, **highlight one query block at a time** (e.g., `Query 1` through `Query 6`) and click **Run** (`Ctrl+Enter` / `Cmd+Enter`).
4. For each query result, click **Export** → **Copy as JSON** (or **Download CSV** / **Copy as Markdown**) and paste the output into a schema-only evidence file (e.g., `FINSIGHT_PUBLIC_SCHEMA_EVIDENCE.md`).
5. Do **not** run any `CREATE`, `ALTER`, `GRANT`, `REVOKE`, or migration scripts during this collection step.

---

## 3. Copy-Paste-Ready Read-Only SQL Collection Script

```sql
-- ============================================================================
-- FinSight `public` Schema-Only Evidence Collection Script (READ-ONLY)
-- Target Tables:
--   profiles, customers, accounts, transactions,
--   fraud_alerts, merchant_metrics, customer_segments
-- Instructions: Highlight one Query block at a time and click Run.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- Query 1: Table Existence Check in `public`
-- Expected output: Up to 7 rows confirming which required tables exist,
-- their table_type ('BASE TABLE' or 'VIEW'), and relation owner.
-- ----------------------------------------------------------------------------
SELECT
    n.nspname AS schema_name,
    c.relname AS table_name,
    CASE c.relkind
        WHEN 'r' THEN 'BASE TABLE'
        WHEN 'p' THEN 'PARTITIONED TABLE'
        WHEN 'v' THEN 'VIEW'
        WHEN 'm' THEN 'MATERIALIZED VIEW'
        ELSE c.relkind::text
    END AS object_type,
    pg_get_userbyid(c.relowner) AS table_owner
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN (
      'profiles',
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchant_metrics',
      'customer_segments'
  )
ORDER BY c.relname;


-- ----------------------------------------------------------------------------
-- Query 2: Columns, Data Types (UUID vs TEXT Check), Nullability, Defaults
-- Expected output: Every column for the 7 tables, including data_type,
-- udt_name (e.g., uuid vs text/varchar), is_nullable, and column_default.
-- Pay special attention to `id`, `user_id`, and `customer_id` types.
-- ----------------------------------------------------------------------------
SELECT
    c.table_name,
    c.ordinal_position,
    c.column_name,
    c.data_type,
    c.udt_name,
    c.character_maximum_length,
    c.is_nullable,
    c.column_default
FROM information_schema.columns c
WHERE c.table_schema = 'public'
  AND c.table_name IN (
      'profiles',
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchant_metrics',
      'customer_segments'
  )
ORDER BY c.table_name, c.ordinal_position;


-- ----------------------------------------------------------------------------
-- Query 3: Primary Key and Foreign Key Constraints
-- Expected output: All PRIMARY KEY and FOREIGN KEY constraints across the
-- 7 tables, showing local column -> referenced schema/table/column.
-- ----------------------------------------------------------------------------
SELECT
    tc.table_name,
    tc.constraint_name,
    tc.constraint_type,
    kcu.column_name AS local_column,
    ccu.table_schema AS referenced_schema,
    ccu.table_name AS referenced_table,
    ccu.column_name AS referenced_column
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu
  ON tc.constraint_catalog = kcu.constraint_catalog
 AND tc.constraint_schema = kcu.constraint_schema
 AND tc.constraint_name = kcu.constraint_name
LEFT JOIN information_schema.constraint_column_usage ccu
  ON tc.constraint_catalog = ccu.constraint_catalog
 AND tc.constraint_schema = ccu.constraint_schema
 AND tc.constraint_name = ccu.constraint_name
WHERE tc.table_schema = 'public'
  AND tc.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY')
  AND tc.table_name IN (
      'profiles',
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchant_metrics',
      'customer_segments'
  )
ORDER BY tc.table_name, tc.constraint_type, tc.constraint_name, kcu.ordinal_position;


-- ----------------------------------------------------------------------------
-- Query 4: RLS Enabled/Forced Status and All Applicable `pg_policies`
-- Expected output:
--   4a) rls_enabled / rls_forced flags per table.
--   4b) Every RLS policy (policyname, permissive, roles, cmd, qual, with_check)
--       on the 7 tables so we can verify auth.uid() / JWT claim expectations.
-- ----------------------------------------------------------------------------
-- 4a: RLS status per table
SELECT
    n.nspname AS schema_name,
    c.relname AS table_name,
    c.relrowsecurity AS rls_enabled,
    c.relforcerowsecurity AS rls_forced
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN (
      'profiles',
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchant_metrics',
      'customer_segments'
  )
ORDER BY c.relname;

-- 4b: RLS policy definitions
SELECT
    p.schemaname AS schema_name,
    p.tablename AS table_name,
    p.policyname,
    p.permissive,
    p.roles,
    p.cmd,
    p.qual AS using_expression,
    p.with_check AS with_check_expression
FROM pg_catalog.pg_policies p
WHERE p.schemaname = 'public'
  AND p.tablename IN (
      'profiles',
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchant_metrics',
      'customer_segments'
  )
ORDER BY p.tablename, p.policyname;


-- ----------------------------------------------------------------------------
-- Query 5: Existing Schema and Table Privileges for NEXUS / Supabase Roles
-- Expected output:
--   5a) Whether each role exists and holds USAGE on schema `public`.
--   5b) Explicit table-level privileges (SELECT, INSERT, UPDATE, DELETE, etc.)
--       for PUBLIC, anon, authenticated, nexus_api_role, and nexus_worker_role.
-- ----------------------------------------------------------------------------
-- 5a: Role existence and `public` schema USAGE check
SELECT
    r.rolname AS role_name,
    r.rolsuper AS is_superuser,
    r.rolbypassrls AS bypasses_rls,
    has_schema_privilege(r.oid, 'public', 'USAGE') AS has_public_usage
FROM pg_catalog.pg_roles r
WHERE r.rolname IN (
    'anon',
    'authenticated',
    'service_role',
    'nexus_api_role',
    'nexus_worker_role'
)
ORDER BY r.rolname;

-- 5b: Table privileges on the 7 `public` tables
SELECT
    tp.table_schema,
    tp.table_name,
    tp.grantee,
    tp.privilege_type,
    tp.is_grantable
FROM information_schema.table_privileges tp
WHERE tp.table_schema = 'public'
  AND tp.table_name IN (
      'profiles',
      'customers',
      'accounts',
      'transactions',
      'fraud_alerts',
      'merchant_metrics',
      'customer_segments'
  )
  AND tp.grantee IN (
      'PUBLIC',
      'anon',
      'authenticated',
      'nexus_api_role',
      'nexus_worker_role'
  )
ORDER BY tp.table_name, tp.grantee, tp.privilege_type;


-- ----------------------------------------------------------------------------
-- Query 6: RLS Identity Functions (`auth.uid()`, `auth.role()`, `auth.jwt()`)
-- and Any `public` Helper Functions Referenced by RLS
-- Expected output: Exact function source definitions (`pg_get_functiondef`)
-- confirming how `auth.uid()` reads `request.jwt.claim.sub` vs `request.jwt.claims`.
-- ----------------------------------------------------------------------------
SELECT
    n.nspname AS schema_name,
    p.proname AS function_name,
    pg_get_userbyid(p.proowner) AS function_owner,
    p.prosecdef AS is_security_definer,
    p.proconfig AS function_config,
    pg_get_functiondef(p.oid) AS function_definition
FROM pg_catalog.pg_proc p
JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
WHERE (
    n.nspname = 'auth'
    AND p.proname IN ('uid', 'role', 'jwt', 'email')
)
   OR (
    n.nspname = 'public'
    AND p.proname IN ('is_admin', 'get_my_role', 'current_customer_id', 'has_role')
)
ORDER BY n.nspname, p.proname;
```

---

## 4. Expected Output Summary

| Query | Purpose | What It Confirms |
|---|---|---|
| **Query 1** | Table existence & ownership | Confirms all 7 tables exist in `public` and identifies their owner. |
| **Query 2** | Column catalog & types | Confirms exact column names (e.g., `balance` vs `current_balance`) and whether `customer_id` is `uuid` or `text` (`CUST-xxxx`). |
| **Query 3** | PK / FK relationships | Confirms join keys between `profiles`, `customers`, `accounts`, `transactions`, and `fraud_alerts`. |
| **Query 4** | RLS status & `pg_policies` | Confirms whether RLS is enabled/forced and how policies filter by `auth.uid()`, `customer_id`, or role. |
| **Query 5** | Schema & table grants | Confirms whether `nexus_api_role` / `nexus_worker_role` exist and what `SELECT` grants or `PUBLIC` grants exist on `public.*`. |
| **Query 6** | `auth.uid()` & RLS helpers | Confirms the exact `current_setting(...)` keys read by `auth.uid()` so `PostgresUnitOfWork.set_actor_context()` matches live Supabase behavior. |

---

## 5. Exact Evidence Still Needed Before Migration `0003` Can Receive a GO Decision

Migration `0003` (`migrations/0003_milestone3_readonly_data_gateway.sql`) remains **NO-GO** until the owner supplies the output of the queries above confirming all of the following:

1. **Exact Table & Column Names (Query 1 & Query 2):**
   - Verified column names for `profiles`, `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchant_metrics`, and `customer_segments` (replacing all unverified column assumptions in `0003`).
2. **Customer Identifier Data Type (Query 2 & Query 3):**
   - Verified whether `customer_id` (and `profiles.id` / `customers.id`) is `uuid`, `text` (e.g. `CUST-xxxx`), or another type, and how `profiles.id` maps to `customers`.
3. **RLS Policy Compatibility (Query 4 & Query 6):**
   - Exact `pg_policies` `USING` expressions on all 7 tables and exact `auth.uid()` / `auth.jwt()` definitions, confirming that transaction-local `set_config('request.jwt.claim.sub', ...)` + `set_config('request.jwt.claims', ...)` satisfies `public` RLS policies without `BYPASSRLS`.
4. **Portfolio Aggregate Table Isolation (Query 4 & Query 5):**
   - Confirmation of whether `merchant_metrics` and `customer_segments` have RLS enabled and whether `PUBLIC` / `anon` / `authenticated` privileges allow or restrict aggregate reads for `business_analyst` and `admin`.
5. **Runtime Role & Privilege Prerequisites (Query 5):**
   - Confirmation of existing grants on `public` for `nexus_api_role` and `nexus_worker_role` (or exact minimal `GRANT SELECT` statements required for `SECURITY INVOKER` functions in `0003`).
