# PHASE 16.19 — Frontend Role and Authentication Alignment Report

**Date:** 2026-12-20  
**Scope:** Local exported FinSight AI React/TypeScript frontend (`scratch/frontend-audit-source/src/`)  
**Important Note:** These changes were implemented and verified in the local exported audit copy only; **Google AI Studio live source has NOT been modified** and requires manual synchronization of the files listed below.

---

## 1. Changes Implemented Locally

1. **`src/App.tsx:205-211`:** Restricted `/app/nexus` route guard to `ADMIN` and `BUSINESS_ANALYST` only; `RISK_FRAUD_ANALYST` now receives `<AccessDeniedPage />`.
2. **`src/components/layout/Sidebar.tsx:150-156`:** Removed `'RISK_FRAUD_ANALYST'` from `id: 'nexus'` `allowedRoles` (now `['ADMIN', 'BUSINESS_ANALYST']`).
3. **`src/services/nexusApi.ts:241-254`:**
   - Updated `canRoleAccessNexusWorkspace(role)` to return `true` only for `'ADMIN'` and `'BUSINESS_ANALYST'`.
   - Updated `getPermittedNexusAgentsForRole(role)` so `BUSINESS_ANALYST` sees `['nexus', 'atlas']` only (`FINN` removed), and `RISK_FRAUD_ANALYST` / `CUSTOMER` / `UNASSIGNED` see `[]`.
4. **`src/services/databaseService.ts:1-40`:** Replaced legacy `localStorage.getItem('finsight_token')` in `getAuthHeader()` with `async function getAuthHeader()` calling `await getVerifiedSupabaseAccessToken()` (from `./ragApi`), failing closed when no verified Supabase session exists.
5. **`tests/nexus_integration.test.ts:647-687`:** Updated role-visibility assertions to verify `RISK_FRAUD_ANALYST` is excluded from `/app/nexus`, `Sidebar`, and `getPermittedNexusAgentsForRole`, and `BUSINESS_ANALYST` sees `['nexus', 'atlas']` only.

---

## 2. Files Requiring Transfer to Google AI Studio
- `src/App.tsx`
- `src/components/layout/Sidebar.tsx`
- `src/services/nexusApi.ts`
- `src/services/databaseService.ts`
- `src/pages/app/AdminDashboard.tsx` (Phase 16.17 read-only `<select>` disablement)
- `server.ts`, `src/server/auth.ts`, `src/server/customerFinancialService.ts` (Phases 16.16–16.18 Express hardening)
