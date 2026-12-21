# Final Database Approval Report V3 — NEXUS Phase 15

**Migration Decisions:**
- **Migration `0001` (`0001_milestone1_agent_system_core.sql`):** **GO (Subject to Owner M1 Approval Gate & Collision Check)**
- **Migration `0002` (`0002_milestone2_runtime_roles_and_rls.sql`):** **GO (Subject to Owner M2 Approval Gate)**
- **Migration `0003` (`0003_milestone3_readonly_data_gateway.sql`):** **NO-GO** *(Cannot be executed safely because `public.customers`, `public.accounts`, `public.transactions`, `public.fraud_alerts`, and `public.merchants` have RLS enabled with **ZERO policies**, and `nexus_api_role`/`nexus_worker_role` do not yet exist in Supabase).*

---

## Issue Classification

| # | Issue | Classification | Evidence |
|---|---|---|---|
| **1** | Actual `public` column & type mapping (`accounts`, `transactions`, `fraud_alerts`, `customers`, `merchants`, `profiles`) | **RESOLVED AND TESTED** | `0003`, `PostgresReadOnlyToolSource`, and `ALLOWED_RESOURCES` updated to exact verified columns (`TEXT` IDs, `amount_inr`, `loss_amount_inr`, `txn_datetime`, `fraud_type`, `rule_triggered`, `alert_status`, `alert_date`; removed `a.balance`). |
| **2** | Missing `merchant_metrics` & `customer_segments` tables | **RESOLVED AND TESTED** | Removed from `0003`, `rollback_agent_system.sql`, `ALLOWED_RESOURCES`; live calls return `501` (`UnsupportedLiveAnalyticsError`), zero synthetic fallback. |
| **3** | `auth.uid()` / `auth.role()` / `auth.jwt()` + `is_local=true` GUC propagation | **RESOLVED LOCALLY — LIVE VERIFICATION REQUIRED** | `PostgresUnitOfWork.set_actor_context` propagates verified server-side claims (`is_local=true`). Not cryptographic auth by itself; requires verified JWT before `unit_of_work`. |
| **4** | **Zero RLS policies** on `customers`, `accounts`, `transactions`, `fraud_alerts`, `merchants` | **BLOCKED BY MISSING EXTERNAL INFORMATION / MIGRATION** | Verified evidence confirms only `profiles` has RLS policies; the 5 financial tables are default-deny under RLS. |
| **5** | Missing `nexus_api_role` & `nexus_worker_role` and `public` `SELECT` grants | **BLOCKED BY MISSING EXTERNAL INFORMATION / APPROVAL** | Only `anon`, `authenticated`, `service_role` exist (`service_role` has `BYPASSRLS=true` and is prohibited). |
| **6** | Dependency-safe rollback (`0001`, `0002`, `0003`) without `CASCADE` | **RESOLVED AND TESTED** | `scripts/db/rollback_agent_system.sql` drops all `agent_system` objects (`TEXT` signatures for `0003`) with `RESTRICT`. |
