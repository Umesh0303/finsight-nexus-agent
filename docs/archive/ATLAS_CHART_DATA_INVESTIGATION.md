# ATLAS Chart Data Investigation

**Date:** 2026-12-24  
**Observed Dashboard ID:** `dash-96797fd75e8c`  
**Mode:** Diagnostic only (zero code, schema, or deployment changes made).

---

## 1. Root Cause

The NEXUS backend **does** generate and return complete, non-empty chart datasets for all four ATLAS charts (`merchant-volume-bar`, `merchant-tx-trend-line`, `category-share-donut`, `segment-distribution-pie`).

However, there is a **schema-shape expectation mismatch between `chart.series` and `chart.data`**:
- In `DashboardChart` (`src/agents/atlas/schemas.py:121-133` and `src/agents/atlas/analyzers.py:617-701`), **`chart.series` contains metadata descriptors only** (`[{"key": "<field>", "label": "<display_label>"}]`), while the actual data points reside in the **sibling `chart.data` array** (`[{ [x_axis]: ..., [series_key]: ... }]`).
- In `PHASE19_FRONTEND_INTEGRATION_CONTRACTS.md`, `series` and `data` were listed without specifying the inner `{ key, label }` vs. row-object contract.
- Consequently, the external FinSight AI frontend chart component (maintained in Google AI Studio outside this backend workspace) looks for series points inside `chart.series` (e.g., `series[i].data` / `series[i].points` or `series` as a point array) rather than reading `chart.data` keyed by `chart.x_axis` and `series[i].key`, causing all four charts to display `"No chart series points returned."` even though `kpis` (`305001.25`, `5480`, `3`, `2250`) render from the exact same `filtered_rankings` and `filtered_segments`.

---

## 2. Backend Findings

1. **Tool Outputs (`src/agents/atlas/data_provider.py:48-100`):**
   - `SyntheticAtlasFixtureSource.fetch_merchant_analytics` returns 3 valid merchants (`merch-001` Fresh Market Co `$148,500.00` / `1920` tx, `merch-002` Metro Transit & Mobility `$64,200.50` / `3150` tx, `merch-003` Apex Electronics `$92,300.75` / `410` tx). Sum = `305001.25`, `5480` tx.
   - `SyntheticAtlasFixtureSource.fetch_customer_segmentation` returns 3 valid segments (`mass_affluent` `420`, `everyday_essentials` `1150`, `digital_first` `680`). Sum = `2250`.
2. **Chart Generation (`src/agents/atlas/analyzers.py:617-701`):**
   - Verified via live local execution of `AtlasAgent.analyze(...)` that `AtlasBusinessAnalyzer.build_dashboard(...)` populates all 4 `DashboardChart` objects with 3 `data` items each.
3. **Persistence & Aggregation (`src/agents/atlas/agent.py:101-105`, `src/data_access/phase19_postgres_repos.py:55,76`, `src/validation/aggregator.py:155-156`):**
   - `AtlasDashboardContract.model_dump(mode="json")` and `PostgresDashboardRepository` preserve both `series` and `data` verbatim without dropping or renaming fields.

---

## 3. API Response Findings

- `POST /api/v1/agent/dashboards/generate` and `GET /api/v1/agent/dashboards/{dashboard_id}` (`src/api/v1/dashboards.py:62-106`) return `AtlasDashboardContract` directly.
- Each chart in `charts[]` has:
  - `x_axis`: string key present in every `data[]` row.
  - `y_axis`: string key present in every `data[]` row.
  - `series`: `[{"key": "...", "label": "..."}]` (no nested `data`/`points` array).
  - `data`: `Array<Record<string, string | number>>` (3 populated objects per chart).

---

## 4. Frontend Findings

- The Phase 19.8 FinSight AI React/TypeScript frontend lives in Google AI Studio (not in this backend repository).
- Based on the observed UI state â€” KPI cards populated (`305001.25`, `5480`, `3`, `2250`) alongside `"No chart series points returned."` on all four charts â€” the frontend is successfully receiving `AtlasDashboardContract`, but its chart mapper is reading points from `chart.series` rather than mapping `chart.data` via `chart.x_axis` and `chart.series[i].key`.

---

## 5. Evidence for Each Missing Chart (Observed Backend Output)

1. **`merchant-volume-bar` (`bar` â€” Merchant Volume Ranking):**
   - `x_axis`: `"merchant_name"`, `y_axis`: `"gross_volume"`, `series`: `[{"key": "gross_volume", "label": "Volume (USD)"}]`
   - `data`: 3 rows (`Fresh Market Co`: `148500.0`, `Apex Electronics`: `92300.75`, `Metro Transit & Mobility`: `64200.5`).
2. **`merchant-tx-trend-line` (`line` â€” Transaction Count & Volume Distribution):**
   - `x_axis`: `"merchant_name"`, `y_axis`: `"transaction_count"`, `series`: `[{"key": "transaction_count", "label": "Transactions"}, {"key": "gross_volume", "label": "Volume (USD)"}]`
   - `data`: 3 rows with both `transaction_count` and `gross_volume`.
3. **`category-share-donut` (`donut` â€” Volume Share by Merchant Category):**
   - `x_axis`: `"category"`, `y_axis`: `"gross_volume"`, `series`: `[{"key": "gross_volume", "label": "Share (USD)"}]`
   - `data`: 3 rows (`groceries`: `148500.0`, `electronics`: `92300.75`, `transport`: `64200.5`).
4. **`segment-distribution-pie` (`pie` â€” Customer Segmentation Distribution):**
   - `x_axis`: `"segment_name"`, `y_axis`: `"customer_count"`, `series`: `[{"key": "customer_count", "label": "Customers"}]`
   - `data`: 3 rows (`everyday_essentials`: `1150`, `digital_first`: `680`, `mass_affluent`: `420`).

---

## 6. Recommended Fix

1. **Frontend (Primary â€” Google AI Studio):** Update the ATLAS chart component to bind Recharts/chart data directly from `chart.data`, using `chart.x_axis` as the category/X key and each `seriesItem.key` (with `seriesItem.label`) as the plotted numeric series.
2. **Contract Documentation (`PHASE19_FRONTEND_INTEGRATION_CONTRACTS.md`):** Explicitly document `series: Array<{ key: string, label: string }>` and `data: Array<Record<string, string | number>>`.
3. **Optional Backend Additive Compatibility (`src/agents/atlas/analyzers.py`):** If the frontend cannot be updated immediately, optionally attach `"data": [{"x": row[x_axis], "y": row[s["key"]]} ...]` inside each `series` entry alongside top-level `chart.data` (strictly additive, zero fabrication).

---

## 7. Regression Test Plan

Add assertions in `tests/phase19/test_phase19_agent_expansion.py` verifying for all 4 charts (`merchant-volume-bar`, `merchant-tx-trend-line`, `category-share-donut`, `segment-distribution-pie`):
1. `len(chart["data"]) > 0` for unfiltered dashboards.
2. `chart["x_axis"]` and `chart["y_axis"]` exist in every `chart["data"]` row.
3. Every `s["key"]` in `chart["series"]` exists as a numeric (`int | float`) value in every `chart["data"]` row.
4. Both `POST /api/v1/agent/dashboards/generate` and `GET /api/v1/agent/tasks/{task_id}/result` (`structured_outputs.atlas`) satisfy invariants 1â€“3.
