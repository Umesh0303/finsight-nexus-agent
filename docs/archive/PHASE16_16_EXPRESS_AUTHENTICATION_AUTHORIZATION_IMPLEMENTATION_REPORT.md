# PHASE 16.16 — Express Authentication and Route Authorization Implementation Report

**Date:** 2026-12-20  
**Scope:** FinSight Express backend (`scratch/frontend-audit-source/server.ts` and `src/server/auth.ts`)  
**Status:** **IMPLEMENTED & TYPE-CHECKED** *(Full Express HTTP regression suite executed in Phase 16.20)*

---

## 1. Baseline & Gaps Addressed
- `normalizeRole()` in `src/server/auth.ts:74-81` defaulted unknown/empty roles to `'customer'`.
- `authenticate()` in `server.ts:206-256` defaulted unprofiled Supabase users to `'customer'` / `'ACTIVE'`.
- Protected `/api/data/*` endpoints used `supabaseAdminClient` (`SUPABASE_SERVICE_ROLE_KEY`) without `requireRole(...)` middleware, allowing `risk_analyst`, `business_analyst`, `unassigned`, and `customer` to bypass PostgreSQL RLS.

## 2. Changes Implemented
- **`src/server/auth.ts:80`:** Updated `normalizeRole()` fallback from `'customer'` to `'unassigned'`.
- **`server.ts:206-256` (`authenticate`):**
  - Unprofiled Supabase users (`PGRST205` or missing `profile` row) now fail closed to `role = 'unassigned'` and `accountStatus = 'PENDING_APPROVAL'` (never `'customer'` / `'ACTIVE'`).
- **`server.ts:292-311` (`requireRole`):**
  - Normalizes `user.role` via `normalizeRole(user.role)` and rejects non-`ACTIVE` accounts (`403`) and unauthorized roles (`403`) before any route handler executes `supabaseAdminClient` queries.
- **`server.ts:1866-3060` (Route-Level `requireRole` Enforcement):**
  - `GET /api/data/merchants`: `requireRole('admin', 'business_analyst')`
  - `GET /api/data/platform-metrics`, `/api/data/fraud-alerts`, `/api/data/risk-metrics`, `/api/data/category-spending`, `/api/data/customer-segments`, `/api/data/transaction-trends`, `/api/data/analyst-metrics`, `/api/data/financial-summary`, `PATCH /api/data/support-cases/:id/resolve`: `requireRole('admin')`
  - `GET/POST /api/data/support-cases`: `requireRole('admin', 'business_analyst', 'risk_analyst', 'customer')` (blocks `unassigned`)
  - `GET /api/data/transactions`, `/api/data/customers`, `/api/data/accounts`, `/api/data/customer-dossier`: `requireRole('admin', 'customer')` (blocking `risk_analyst`, `business_analyst`, `unassigned` in 16.16; `customer` shut down in Phase 16.18)
  - Exported `{ app, authenticate, requireRole }` under `FINSIGHT_SKIP_LISTEN === '1' || NODE_ENV === 'test'` for direct HTTP testing.
