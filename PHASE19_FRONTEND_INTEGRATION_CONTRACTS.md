# Phase 19 — FinSight Frontend Integration Contracts

The FinSight AI React/TypeScript frontend is maintained separately in Google AI Studio.
This document defines the verified backend API and JSON contracts exposed by the NEXUS backend for Phase 19.

## 1. Unified Task Result (`GET /api/v1/agent/tasks/{task_id}/result`)

`AggregatedTaskResult` now includes `structured_outputs`, keyed by agent name (`"atlas"`, `"sherlock"`, `"finn"`), while preserving all existing fields (`findings`, `evidence_references`, `metrics`, `recommendations`, `execution_trace`, `execution_metrics`).

## 2. ATLAS — Interactive Business Dashboards

### Endpoints
- `POST /api/v1/agent/dashboards/generate` (Roles: `admin`, `business_analyst`)
- `GET /api/v1/agent/dashboards/{dashboard_id}` (Roles: `admin`, `business_analyst`)
- Also returned via `structured_outputs.atlas` on NEXUS task results.

### Contract (`AtlasDashboardContract`)
- `dashboard_id`: `string`
- `title`: `string`
- `description`: `string`
- `generated_at`: ISO-8601 UTC timestamp
- `data_source`: `string` (e.g. `"synthetic_fixture"`)
- `filters`: `Array<{ filter_id, label, filter_type: "date_range" | "select" | "multi_select", options: Array<{ value, label }>, selected_values: string[] }>`
- `kpis`: `Array<{ kpi_id, label, value, unit, period, trend_direction: "up" | "down" | "neutral", change_pct, drill_down_ref }>`
- `charts`: `Array<{ chart_id, chart_type: "bar" | "line" | "pie" | "donut", title, x_axis, y_axis, series, data, applicable_filters, cross_filter_key, drill_down_enabled }>`
- `tables`: `Array<{ table_id, title, columns, rows, applicable_filters, drill_down_key }>`
- `metadata`: `{ is_mock, currency, period_label, cross_filtering_enabled, drill_down_enabled, applied_filters }`

## 3. SHERLOCK — Fraud Investigation & Case Management

### Endpoints
- `POST /api/v1/agent/fraud-cases` (Roles: `admin`, `risk_analyst`) -> `201 Created`
- `GET /api/v1/agent/fraud-cases?customer_id=&status=` (Roles: `admin`, `risk_analyst`)
- `GET /api/v1/agent/fraud-cases/{case_id}` (Roles: `admin`, `risk_analyst`)
- `POST /api/v1/agent/fraud-cases/{case_id}/verification` (Roles: `admin`, `risk_analyst`)
- `POST /api/v1/agent/fraud-cases/{case_id}/review` (Roles: `admin`, `risk_analyst`)
- Also returned via `structured_outputs.sherlock` on NEXUS task results:
  `{ investigation_id, customer_id, transaction_id, alert_id, merchant_details, suspicious_indicators, supporting_evidence, risk_level: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL", risk_score, investigation_summary, recommended_next_steps, data_source, execution_status }`.

### HITL Safety Guarantees
- `CustomerVerificationRecord` is stored separately from `FraudCaseReviewRecord`.
- `CONFIRM_FRAUD` requires at least one `evidence_references` entry (returns `422` otherwise).
- `idempotency_key` prevents duplicate review submissions (`409` on conflicting replay).

## 4. FINN — Personal Financial Intelligence

Returned via `structured_outputs.finn` on NEXUS task results (Roles: `admin` only until customer self-service RLS is approved):
- `customer_id`, `account_summary`, `total_balance`, `income_summary`, `expense_summary`, `spending_categories`, `cash_flow`, `trends`, `recurring_payments`, `insights`, `recommendations`, `reporting_period`, `data_source`.
