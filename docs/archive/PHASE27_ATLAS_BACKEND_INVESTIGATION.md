# Phase 27 â€” ATLAS Backend Fixture and Persistence Investigation

**Date:** 2026-12-24  
**Mode:** Strictly READ-ONLY investigation (no code, migration, environment, or Render changes made).

---

## 1. Current Architecture and Data Flow

### Direct Dashboard API (`POST /api/v1/agent/dashboards/generate`)
1. `src/api/v1/dashboards.py:62-95` (`generate_dashboard`):
   - Authorizes `DashboardRole.ADMIN` or `DashboardRole.BUSINESS_ANALYST` via `_require_dashboard_role(identity)` and `PermissionEngine.authorize_agent(..., AgentName.ATLAS)`.
   - Instantiates `AtlasAgent(permission_engine=perm)` **without** passing a `data_provider` or checking `settings.enable_live_agent_data`.
2. `src/agents/atlas/agent.py:34-41` (`AtlasAgent.__init__`):
   - Defaults `self._provider` to `GatewayAtlasDataProvider(permission_engine=permission_engine)`.
3. `src/agents/atlas/data_provider.py:106-127` (`GatewayAtlasDataProvider.__init__`):
   - When `tool_registry is None`, defaults to `SyntheticAtlasFixtureSource` (`data_source="synthetic_fixture"`, `is_mock=True`).
4. `src/agents/atlas/agent.py:114-243` (`AtlasAgent.analyze`):
   - Calls `fetch_merchant_analytics` and `fetch_customer_segmentation` through `ApprovedToolGateway.invoke(...)`.
   - Runs `AtlasBusinessAnalyzer.analyze_merchant_rollups`, `analyze_segments`, and `build_dashboard` (`src/agents/atlas/analyzers.py:298-764`) to build KPIs, 4 charts, and 2 tables.
   - Persists `AtlasDashboardContract` via `_get_dashboard_repo(request)` (`InMemoryDashboardRepository` or `PostgresDashboardRepository`).

### NEXUS Orchestrator (`POST /api/v1/agent/tasks`)
1. `src/agents/nexus/orchestrator.py:70-110`:
   - When `settings.enable_live_agent_data` is `False` (default), `AtlasAgent` uses `SyntheticAtlasFixtureSource`.
   - When `settings.enable_live_agent_data` is `True`, `NexusOrchestrator` passes `PostgresReadOnlyToolSource(postgres_db).as_atlas_registry()` (`data_source="supabase_postgres"`, `is_mock=False`), which currently raises `UnsupportedLiveAnalyticsError` for both ATLAS tools.

---

## 2. Exact Synthetic Fixture Locations

- **`src/agents/atlas/data_provider.py:51-77`** (`SyntheticAtlasFixtureSource.fetch_merchant_analytics`):
  - `merch-001`: `"Fresh Market Co"`, `"groceries"`, `"148500.00"`, `1920`
  - `merch-002`: `"Metro Transit & Mobility"`, `"transport"`, `"64200.50"`, `3150`
  - `merch-003`: `"Apex Electronics"`, `"electronics"`, `"92300.75"`, `410`
  - *(Total volume = `305001.25`; total transactions = `5480`)*
- **`src/agents/atlas/data_provider.py:79-100`** (`SyntheticAtlasFixtureSource.fetch_customer_segmentation`):
  - `"mass_affluent"`: `420`, avg `"2450.00"`
  - `"everyday_essentials"`: `1150`, avg `"780.50"`
  - `"digital_first"`: `680`, avg `"1320.25"`
  - *(Total segmented customers = `2250`)*
- **Origin:** Hardcoded Python fixture lists inside `SyntheticAtlasFixtureSource` (not seeded from PostgreSQL or external APIs).

---

## 3. Exact Persistence Configuration Implementation

- `Settings.persistence_backend` (`src/config/settings.py:66`): defaults to `"memory"`. Controls **state persistence** (`agent_tasks`, `audit_logs`, `agent_dashboard_results`, `fraud_investigation_cases`).
- `Settings.enable_live_agent_data` (`src/config/settings.py:68`): defaults to `False`. Controls **data source** (`Synthetic*FixtureSource` vs `PostgresReadOnlyToolSource`).
- `src/main.py:66-88`: Instantiates `PostgresDatabase(resolved_settings)` (`role="api"`), `PostgresDashboardRepository`, and `NexusOrchestrator(settings=resolved_settings, postgres_db=app.state.postgres_db)` when `persistence_backend == "postgres"`.
- `src/api/v1/dashboards.py:75`: Does **not** inspect `enable_live_agent_data` or `app.state.postgres_db` â€” always uses synthetic fixtures.
- **Render Runtime Note:** Live Render environment variables are inaccessible in this read-only local audit (prior `/api/v1/ready` inspection showed `database_configured: false`).

---

## 4. Database Schema Suitability

- **`public.merchants`, `public.transactions`, `public.customers`** exist in FinSight Supabase (`src/agents/atlas/contracts.py:72-86`, `migrations/0005_phase18_2_atlas_and_public_rls.sql`). Dedicated `merchant_metrics` / `customer_segments` tables do **not** exist.
- **`migrations/0005_phase18_2_atlas_and_public_rls.sql`** (local draft, not yet executed on Supabase) already defines the two `SECURITY DEFINER` aggregate functions:
  - `agent_system.gw_get_merchant_analytics(p_category, p_merchant_city, p_start_date, p_end_date, p_limit)` -> aggregates `public.merchants` + `public.transactions` (non-PII).
  - `agent_system.gw_get_customer_segments(p_segment_name, p_start_date, p_end_date, p_min_cohort_size)` -> aggregates `public.customers` + `public.transactions` with k-anonymity (`HAVING COUNT(DISTINCT c.customer_id) >= p_min_cohort_size`, minimum `5`).
- **`agent_system.agent_dashboard_results`** (`migrations/0007_phase19_agent_cases_and_dashboards.sql`): Already created in Supabase to persist `AtlasDashboardContract` JSONB payloads.

---

## 5. Missing Repository Methods and Aggregation Queries

1. `PostgresReadOnlyToolSource.fetch_merchant_analytics` (`src/data_access/live_tool_fetchers.py:206-211`) currently raises `UnsupportedLiveAnalyticsError("merchant_metrics")` instead of querying `agent_system.gw_get_merchant_analytics(...)`.
2. `PostgresReadOnlyToolSource.fetch_customer_segmentation` (`src/data_access/live_tool_fetchers.py:213-218`) currently raises `UnsupportedLiveAnalyticsError("customer_segments")` instead of querying `agent_system.gw_get_customer_segments(...)`.
3. `src/api/v1/dashboards.py:75` lacks `enable_live_agent_data` + `PostgresReadOnlyToolSource` wiring (currently only `NexusOrchestrator` checks `enable_live_agent_data`).
4. `PostgresDashboardRepository.get` (`src/data_access/phase19_postgres_repos.py:70-82`) passes `actor_role="admin"` instead of the authenticated caller's `actor_user_id` and `actor_role` (needed for `business_analyst` RLS isolation on `agent_dashboard_results`).

---

## 6. Authorization and RLS Gaps

1. **Unapplied Migrations (`0003` / `0005`):** `agent_system.gw_get_merchant_analytics`, `gw_get_customer_segments`, `atlas_query_budgets`, `atlas_query_audit`, and `public.*` NEXUS RLS policies in `0005` are **local drafts** and have **not** been applied to live Supabase.
2. **`business_analyst` Least-Privilege Boundary:** `0005` grants `business_analyst` `SELECT` only on `public.merchants` (not `public.customers` or `public.transactions`). Therefore, `gw_get_merchant_analytics` and `gw_get_customer_segments` must remain `SECURITY DEFINER` (`SET search_path = ''`, k-anonymity `>= 5`, hourly budget `30`, audit logging) so `business_analyst` receives aggregate metrics without raw customer PII access.
3. **Transaction Mode for `gw_get_*`:** Because `gw_get_*` in `0005` are `VOLATILE` (updating `atlas_query_budgets` and `atlas_query_audit`), they must be invoked inside a standard `unit_of_work(actor_user_id=..., actor_role=...)` rather than a `READ ONLY` transaction, while still performing zero writes to `public.*`.

---

## 7. Recommended Implementation Architecture (Dependency Order)

1. **Database Approval & Migration (`0005` + `0003` prerequisites):** Review, approve, and apply `0005_phase18_2_atlas_and_public_rls.sql` (and required `public` ACL reconciliation) to Supabase so `gw_get_merchant_analytics` and `gw_get_customer_segments` exist and are executable by `nexus_api_role`/`nexus_worker_role`.
2. **Implement Live ATLAS Fetchers (`src/data_access/live_tool_fetchers.py`):** Replace `UnsupportedLiveAnalyticsError` in `fetch_merchant_analytics` and `fetch_customer_segmentation` with parameterized calls to `agent_system.gw_get_merchant_analytics` and `agent_system.gw_get_customer_segments` inside `self._db.unit_of_work(actor_user_id=actor.user_id, actor_role=actor.role.value)`.
3. **Wire Live Provider in Dashboards API (`src/api/v1/dashboards.py`):** When `settings.enable_live_agent_data` is `True` (with `app.state.postgres_db`), construct `AtlasAgent` using `GatewayAtlasDataProvider(..., tool_registry=PostgresReadOnlyToolSource(postgres_db).as_atlas_registry(), data_source="supabase_postgres", is_mock=False)`.
4. **Propagate Caller Identity in `PostgresDashboardRepository.get` (`src/data_access/phase19_postgres_repos.py`):** Accept and pass `actor_user_id` and `actor_role` to `unit_of_work(...)`.
5. **Verify & Enable Flags:** Test live against Supabase, then set `PERSISTENCE_BACKEND=postgres` and `ENABLE_LIVE_AGENT_DATA=true` in Render.

---

## 8. Testing Strategy

- **Unit/Mock Tests:** Verify `PostgresReadOnlyToolSource.fetch_merchant_analytics` and `fetch_customer_segmentation` call `gw_get_*` with `actor_user_id` and `actor_role`, enforce `ADMIN`/`BUSINESS_ANALYST` only (denying `RISK_ANALYST`/`CUSTOMER`), and verify `dashboards.py` switches between `SyntheticAtlasFixtureSource` (`enable_live_agent_data=False`) and `PostgresReadOnlyToolSource` (`enable_live_agent_data=True`).
- **Live PostgreSQL Integration Tests:** Verify `nexus_api_login` executes `gw_get_merchant_analytics` and `gw_get_customer_segments` against Supabase, k-anonymity (`>= 5`) holds, budget (`30/hr`) and `atlas_query_audit` record entries, and `business_analyst` still cannot `SELECT` from `public.customers` or `public.transactions` directly.

---

## 9. Risks and Dependencies

- **Dependency on `0005` & `public` ACLs:** Enabling `ENABLE_LIVE_AGENT_DATA=true` before `0005` is applied to Supabase will fail when calling `gw_get_*` (and will fail for `FINN`/`SHERLOCK` if `0005` `public.*` policies aren't applied).
- **Currency Assumption:** `public.transactions.amount_inr` in `0005` is in INR, whereas `AtlasAgent.analyze` defaults `currency="USD"`; align currency parameter to `"INR"` when reading live `0005` aggregates.
- **K-Anonymity Empty Result:** If a test database has `< 5` customers per segment, `gw_get_customer_segments` returns `[]` (by design) with an ATLAS limitation note.

---

## 10. Exact Files Requiring Modification in a Future Implementation Phase

1. `src/data_access/live_tool_fetchers.py` (`fetch_merchant_analytics`, `fetch_customer_segmentation`)
2. `src/api/v1/dashboards.py` (`generate_dashboard`, `get_dashboard` live provider + caller context)
3. `src/data_access/phase19_postgres_repos.py` (`PostgresDashboardRepository.get` caller `actor_user_id`/`actor_role`)
4. `src/agents/atlas/agent.py` (align default/live currency when `data_source="supabase_postgres"`)
5. `tests/` (new Phase 27 unit & live integration tests for live ATLAS `gw_get_*` fetchers and `dashboards.py` wiring)
6. Supabase SQL Execution (only with explicit owner approval): `migrations/0005_phase18_2_atlas_and_public_rls.sql` (after `PHASE16_PRE_MIGRATION_ACL_RECONCILIATION_DRAFT.sql` / `0003` review).
