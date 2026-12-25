# Phase 29.1 — Remediation Report

**Date:** 2026-12-24

---

## 1. Issues Discovered & Local Changes Applied

### Issue 1 — One-Sided Date Filter Bypass (`LOW`)
- **Affected File:** `migrations/0009_phase29_atlas_live_aggregate_gateway.sql`
- **Problem:** `IF p_start_date IS NOT NULL AND p_end_date IS NOT NULL AND (p_end_date - p_start_date) < 6` allowed a caller to pass `p_start_date` with `p_end_date = NULL` (or vice versa), bypassing the 7-day minimum window check.
- **Before / After:** Added `IF (p_start_date IS NULL) <> (p_end_date IS NULL) THEN RAISE EXCEPTION 'Both start_date and end_date must be provided together.'; END IF;` in both `gw_get_merchant_analytics` and `gw_get_customer_segments`.

### Issue 2 — Static Invariant Test Coverage Gaps (`MEDIUM`)
- **Affected File:** `tests/phase29/test_phase29_atlas_migration_invariants.py`
- **Problem:** Single-occurrence substring checks did not verify both functions had `SECURITY DEFINER`/`SET search_path = ''`, did not check function `REVOKE`/`GRANT EXECUTE`, did not verify atomic `ON CONFLICT` budget updates, and did not check `CASCADE`-free rollback.
- **Before / After:** Strengthened `test_migration_0009_security_and_dependency_invariants` to assert exact counts (`== 2`), paired date validation, function `REVOKE`/`GRANT EXECUTE`, `FORCE RLS`, and `CASCADE`-free rollback of only the 4 Phase 29 objects.

---

## 2. Files Modified / Created
- Modified: `migrations/0009_phase29_atlas_live_aggregate_gateway.sql`
- Modified: `tests/phase29/test_phase29_atlas_migration_invariants.py`
- Created: `PHASE29_1_INDEPENDENT_SECURITY_AUDIT.md`, `PHASE29_1_REMEDIATION_REPORT.md`, `PHASE29_1_STAGING_READINESS.md`
