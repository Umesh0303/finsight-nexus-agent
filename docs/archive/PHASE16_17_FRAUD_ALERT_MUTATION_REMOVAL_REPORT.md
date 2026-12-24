# PHASE 16.17 — Fraud-Alert Mutation Removal Report

**Date:** 2026-12-20  
**Scope:** FinSight Express backend (`server.ts`) and React frontend (`src/services/databaseService.ts`, `src/pages/app/AdminDashboard.tsx`)  
**Status:** **IMPLEMENTED** *(Verified by TypeScript and Phase 16.20 Express HTTP regression tests)*

---

## 1. Mutation Paths Inspected
- **Express:** `PATCH /api/data/fraud-alerts/:id/status` (`server.ts:2354-2389`) previously executed `supabaseAdminClient.from('fraud_alerts').update(...)` for any role except `customer`/`unassigned`.
- **Frontend:** `databaseService.updateFraudAlertStatus()` (`src/services/databaseService.ts:334-349`) called `PATCH /api/data/fraud-alerts/${alertId}/status`, invoked from `AdminDashboard.tsx` (`handleUpdateFraudAlert`) and `RiskDashboard.tsx` (`handleStatusChange`).
- **Alternate paths checked:** No other `.from('fraud_alerts').update/insert/upsert/delete` calls exist in `server.ts`, `src/server/*`, or `src/*`.

## 2. Changes Implemented
- **`server.ts` (`PATCH /api/data/fraud-alerts/:id/status`):** Removed `supabaseAdminClient.from('fraud_alerts').update(...)` completely; endpoint now fails closed with `HTTP 403` and `error_code: 'fraud_alert_mutation_disabled'` for all roles (`admin`, `business_analyst`, `risk_analyst`, `customer`, `unassigned`).
- **`src/services/databaseService.ts`:** `updateFraudAlertStatus()` now returns `{ success: false, error: 'Fraud alert status mutations are disabled under the read-only security policy.' }` without issuing any `PATCH` request.
- **`src/pages/app/AdminDashboard.tsx`:** Disabled the fraud-alert status `<select>` control (`disabled`, `title="Read-only mode: fraud alert status mutations are disabled"`).
- **Read-only investigation preserved:** `GET /api/data/fraud-alerts` and `GET /api/data/risk-metrics` remain intact for `admin` only.
