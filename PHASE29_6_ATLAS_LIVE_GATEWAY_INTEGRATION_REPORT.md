# Phase 29.6 — ATLAS Live Gateway Integration Report

**Date:** 2026-12-25
**Scope:** Wire ATLAS live merchant analytics and customer segmentation tools (`PostgresReadOnlyToolSource`) to the Phase 29 `SECURITY DEFINER` PostgreSQL aggregate gateway (`migrations/0009_phase29_atlas_live_aggregate_gateway.sql`) while keeping live access gated behind `ENABLE_LIVE_AGENT_DATA`.

---

## 1. Implementation Details

### A. `src/data_access/live_tool_fetchers.py`
- **Allowlisted Columns (`_ALLOWED_COLUMNS`):** Added Phase 29 ATLAS aggregate gateway columns: `merchant_name`, `total_volume`, `tx_count`, `segment_name`, `customer_count`, and `avg_spend` (alongside existing `merchant_id` and `category`).
- **Role-Scoped Actor Validation (`_validate_actor_identity`):**
  - Preserved `_RAW_FINANCIAL_ALLOWED_ROLES = frozenset({DashboardRole.ADMIN})` for raw FINN/SHERLOCK tools (`fetch_accounts`, `fetch_transactions`, `fetch_fraud_alerts`), keeping `BUSINESS_ANALYST`, `RISK_ANALYST`, `CUSTOMER`, and `UNASSIGNED` denied.
  - Added `_ATLAS_GATEWAY_ALLOWED_ROLES = frozenset({DashboardRole.ADMIN, DashboardRole.BUSINESS_ANALYST})` for ATLAS aggregate gateway tools (`fetch_merchant_analytics`, `fetch_customer_segmentation`), keeping `RISK_ANALYST`, `CUSTOMER`, `UNASSIGNED`, inactive accounts, missing identities, and mismatched scopes fail-closed.
- **Transaction Mode (`_query_gateway`):**
  - Added `read_only: bool = True` (preserving `SET TRANSACTION READ ONLY` for FINN/SHERLOCK `STABLE` functions).
  - ATLAS `VOLATILE` gateway functions (`gw_get_merchant_analytics` and `gw_get_customer_segments`) execute with `read_only=False` so `0009` can atomically update `agent_system.atlas_query_budgets` and insert into `agent_system.atlas_query_audit` while runtime roles still hold zero direct table DML grants.
- **Gateway Calls & Response Normalization (`_normalize_atlas_rows`):**
  - `fetch_merchant_analytics` rejects non-empty `customer_ids`, calls `agent_system.gw_get_merchant_analytics()`, validates non-null fields, validates `tx_count >= 0` (non-boolean int), and normalizes `total_volume` as a non-negative finite `Decimal` string (`0.00`).
  - `fetch_customer_segmentation` rejects non-empty `customer_ids`, calls `agent_system.gw_get_customer_segments()`, enforces k-anonymity `customer_count >= 5` as defense-in-depth, and normalizes `avg_spend` as a non-negative finite `Decimal` string (`0.00`).
- **Feature Flag & Rollback Preservation:**
  - `NexusOrchestrator` (`src/agents/nexus/orchestrator.py`) continues to gate live `PostgresReadOnlyToolSource` wiring behind `settings.enable_live_agent_data` (`False` by default, using `SyntheticAtlasFixtureSource` when disabled).
  - `UnsupportedLiveAnalyticsError` remains defined for backward import compatibility.

---

## 2. Changed & Added Files

- [src/data_access/live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py) — Implemented `fetch_merchant_analytics`, `fetch_customer_segmentation`, `_normalize_atlas_rows`, role-scoped `_validate_actor_identity`, and `_query_gateway(..., read_only=...)`.
- [tests/phase29/test_atlas_live_gateway_integration.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/phase29/test_atlas_live_gateway_integration.py) — Added 6 unit tests covering `ADMIN`, `BUSINESS_ANALYST`, `RISK_ANALYST`, unauthorized/inactive/mismatched-scope identities, missing staging configuration, malformed/k-anonymity-violating/error gateway responses, and `ENABLE_LIVE_AGENT_DATA=false` fallback behavior.
- [tests/phase15/test_actual_schema_and_security.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/phase15/test_actual_schema_and_security.py) — Updated the legacy Phase 15 `501` placeholder assertion to verify `gw_get_merchant_analytics` and `gw_get_customer_segments` invocation.
- [tests/phase15/test_live_tool_fetchers_and_wiring.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/phase15/test_live_tool_fetchers_and_wiring.py) — Updated the legacy Phase 15 orchestrator live-mode assertion to verify ATLAS live gateway completion with `contains_mock_data is False`.

---

## 3. Verification & Test Results

| Check | Command | Result |
| --- | --- | --- |
| Ruff Lint | `.\.venv\Scripts\ruff.exe check .` | Passed (`All checks passed!`) |
| Mypy Typecheck | `.\.venv\Scripts\mypy.exe src` | Passed (`Success: no issues found in 113 source files`) |
| Phase 29 Suite | `.\.venv\Scripts\python.exe -m pytest -q tests/phase29` | `22 passed, 1 skipped` (`test_staging_atlas_gw_functions_placeholder` skipped) |
| Full Regression Suite | `.\.venv\Scripts\python.exe -m pytest -q` | `642 passed, 11 skipped, 1 warning in 53.21s` |
| Diff Whitespace | `git diff --check` | Passed (exit code `0`) |

---

## 4. Known Limitations & Required Staging Integration Tests

1. **Mocked Gateway Unit Tests Only:** All `6` new tests in `tests/phase29/test_atlas_live_gateway_integration.py` use mocked PostgreSQL connections (`_FakePool` / `_FakeConn`) because no staging Supabase project is configured locally.
2. **Required Live Staging Tests (Pending Staging Provisioning):**
   - Execute `phase29_2_staging_preflight.sql`, `migrations/0009_phase29_atlas_live_aggregate_gateway.sql`, and `phase29_atlas_verify.sql` in staging.
   - Verify live `gw_get_merchant_analytics` and `gw_get_customer_segments` execution with `nexus_api_login` (`admin` and `business_analyst` succeeding; `risk_analyst`/`customer`/`NULL` raising `42501`; cohort `< 5` suppressed; 31st query/hr raising `54000`; `atlas_query_audit` recording `md5` fingerprints).

---

## 5. Deployment Readiness Decision

**Decision:** `READY FOR STAGING INTEGRATION TESTING — DO NOT ENABLE LIVE DATA IN PRODUCTION YET`

- Application-layer ATLAS live gateway integration is complete, type-checked, lint-clean, and passes all `642` offline regression tests.
- Keep `ENABLE_LIVE_AGENT_DATA=false` in production until migration `0009` is executed and verified in the dedicated staging Supabase project.
