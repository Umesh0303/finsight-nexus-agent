# Phase 16.4 — Secure FinSight RLS Architecture (Option A: Verified-JWT PostgREST)

**Status:** **TECHNICALLY COMPLETE — OWNER AUDIT PENDING** (Not applied to remote Supabase).  
**Migration `0003` Status:** **NO-GO** (remains blocked until Phase 16 RLS is approved/applied and live integration tests pass).

---

## 1. Architecture Priority: Option A (Supabase PostgREST + Verified User JWT + RLS)

NEXUS prioritizes **Option A (`SupabasePostgRESTRepository`)** for reading FinSight `public` tables:

```
Client / Frontend (Supabase Auth JWT)
   │  Authorization: Bearer <verified_user_jwt>
   ▼
NEXUS FastAPI (SupabaseJWTVerifier + public.profiles lookup)
   │  Forwards ONLY the verified user JWT (never service_role, never client metadata)
   ▼
Supabase PostgREST (authenticated role, NOBYPASSRLS)
   │  Cryptographically verifies JWT -> sets auth.uid(), auth.role(), auth.jwt()
   ▼
PostgreSQL RLS Policies on public.customers / accounts / transactions / fraud_alerts / merchants
   │  Derives identity strictly via auth.uid() -> public.profiles.id -> public.profiles.customer_id
   ▼
Read-only SELECT rows (zero INSERT / UPDATE / DELETE / TRUNCATE for authenticated)
```

---

## 2. Final Owner-Approved Access Matrix

| Role | `public.customers` | `public.accounts` | `public.transactions` | `public.fraud_alerts` | `public.merchants` |
|---|---|---|---|---|---|
| **Customer** | Own records (`auth.uid()` → `profiles.customer_id`) | Own records | Own records | **DENIED** | Approved non-PII catalog read |
| **Admin** | Approved access (`public.is_admin()`) | Approved access | Approved access | Approved access | Approved access |
| **Risk Analyst** | **DENIED** | **DENIED** | **DENIED** | **DENIED** | **DENIED** *(until explicitly justified & approved)* |
| **Business Analyst** | **DENIED** (raw PII) | **DENIED** (raw rows) | **DENIED** (raw rows) | **DENIED** | Approved non-PII catalog read |
| **Unassigned** | **DENIED** | **DENIED** | **DENIED** | **DENIED** | **DENIED** |
| **`anon`** | **DENIED** | **DENIED** | **DENIED** | **DENIED** | **DENIED** |

### Risk Analyst Withholding Decision
- The project owner **explicitly withheld** table-wide `risk_analyst` access.
- Because no verified row-level assignment mapping exists between `auth.uid()` (`UUID`) and `public.fraud_alerts.assigned_analyst_id` (`TEXT`), `risk_analyst` is **denied on all four financial tables and `merchants`** in `PHASE16_RLS_MIGRATION_DRAFT.sql`.
- Future phase extensibility is preserved: a separate reviewed migration can introduce assignment-scoped policies once a verified analyst-to-user mapping table exists.

---

## 3. Privilege Audit, Policy Validation & RLS Enforcement
- **Table + Column + Inherited-Role Write Preflight:** `PHASE16_RLS_MIGRATION_DRAFT.sql` aborts (`RAISE EXCEPTION`) if any `INSERT`/`UPDATE`/`DELETE`/`TRUNCATE` (table-level) or `INSERT`/`UPDATE`/`REFERENCES` (column-level) grant exists for `PUBLIC`, `anon`, `authenticated`, or inherited roles.
- **Exact Policy Validation:** Preflight 2 aborts on unexpected policies, wrong-table policy names, or any policy whose `cmd`, `permissive`, `roles`, `with_check`, or `qual` differs (including any `risk_analyst` reference).
- **RLS Enforcement (`ENABLE` vs `FORCE`):** Uses `ENABLE ROW LEVEL SECURITY` (without `FORCE`) so PostgREST `authenticated`/`anon` traffic is strictly enforced without breaking FinSight table-owner maintenance.
- **Rollback:** `PHASE16_RLS_ROLLBACK_DRAFT.sql` drops only the 8 Phase 16 policies without `CASCADE`, leaving `public.profiles` intact.
