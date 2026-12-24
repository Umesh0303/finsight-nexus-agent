# PHASE 16.18 — Customer Self-Service Shutdown Report

**Date:** 2026-12-20  
**Scope:** FinSight Express backend (`server.ts` and `src/server/customerFinancialService.ts`)  
**Status:** **IMPLEMENTED** *(Verified by TypeScript and Phase 16.20 Express HTTP regression tests)*

---

## 1. Customer Financial Access Paths Disabled
- **`server.ts` (`GET /api/data/transactions`, `/api/data/customers`, `/api/data/accounts`, `/api/data/customer-dossier`):**
  - Updated middleware from `requireRole('admin', 'customer')` to `requireRole('admin')`.
  - Any `customer` request now fails closed at `requireRole` with `HTTP 403` before any `supabaseAdminClient` query executes.
- **`server.ts` (`GET /api/data/dashboard-metrics`):**
  - Removed the `customer` and `risk_analyst` metric payloads; both roles now receive `HTTP 403` (`role_dashboard_metrics_disabled`).
- **`src/server/customerFinancialService.ts` (`fetchAuthorizedCustomerFinancialBundle`):**
  - Disabled privileged `supabaseAdmin` financial queries for `/api/chat` and `/api/rag-chat`, returning `{ ok: false, statusCode: 403, code: 'CUSTOMER_SELF_SERVICE_DISABLED' }` before any `customers`, `accounts`, `transactions`, or `merchants` query executes.
  - Non-financial RAG document chat (`/api/rag-chat` without customer financial bundle) and normal authentication (`/api/auth/session`, `/api/auth/logout`) remain intact.
