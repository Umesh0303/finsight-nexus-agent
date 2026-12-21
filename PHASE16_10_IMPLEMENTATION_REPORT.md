# Phase 16.10 — Controlled Backend Authorization Remediation Report

**Implementation Date:** 2026-12-19  
**Final Decision:** **PARTIAL PASS** *(All required Phase 16.10 local backend, Migration `0003` draft, and Phase 16 tests pass, with Ruff/Mypy/compileall green; however, 77 legacy tests across earlier phases still assert the superseded `risk_analyst`/`business_analyst` matrix and were not silently rewritten in bulk, and live Supabase deployment remains blocked on Queries 2–8 + hosted frontend audit).*

---

## 1. Changes Made (Exact Files & Lines)

| File | Lines | Change |
|---|---|---|
| [supabase_repo.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/supabase_repo.py#L158) | 158 | `SupabaseProfileStore.get_user_profile()` now selects `("id", "role", "account_status", "customer_id")`. |
| [resolver.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/identity/resolver.py#L184-L192) | 184–192 | `IdentityService.resolve_identity()` populates `customer_id=profile.customer_id` on `IdentityContext`; `customer` self-service remains disabled (`role_customer_denied`). |
| [policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L17-L28) | 17–28, 60–175 | Emptied `ROLE_AGENT_SCOPE_MATRIX[RISK_ANALYST]` (`{}`), removed `AgentName.FINN` from `BUSINESS_ANALYST`, removed `RISK_SCOPE` from `get_customer_financial_profile`, `get_account_balances`, `get_transaction_history`, `get_fraud_alerts`, and removed `BUSINESS_SCOPE` from `get_customer_financial_profile`. `SherlockAgent`, `FinnAgent`, and `AtlasAgent` architectures preserved. |
| [live_tool_fetchers.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/data_access/live_tool_fetchers.py#L75-L83) | 75–83 | `_validate_actor_identity()` denies `CUSTOMER`, `UNASSIGNED`, `RISK_ANALYST`, and `BUSINESS_ANALYST` from raw financial `gw_*` tools (`admin`-only). |
| [0003_milestone3_readonly_data_gateway.sql](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/migrations/0003_milestone3_readonly_data_gateway.sql#L43-L100) | 43, 74, 100 | Restricted `gw_get_account_balances`, `gw_get_transaction_history`, and `gw_get_fraud_alerts` to `agent_system.current_actor_role() = 'admin'`. |
| [test_phase16_10_backend_remediation.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/phase16/test_phase16_10_backend_remediation.py) | 1–138 | Added Phase 16.10 tests covering `risk_analyst` denial, `business_analyst` denial of `FINN`/raw financial tools, `IdentityContext.customer_id` population, `customer` self-service remaining disabled, and Migration `0003` admin-only check. |
| [test_phase16_rls_and_agent_contracts.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/phase16/test_phase16_rls_and_agent_contracts.py#L150-L170) | 150–170 | Updated RBAC assertions to match the Phase 16.10 matrix (`business_analyst` denied `FINN`, `risk_analyst` denied all agents). |

---

## 2. Exact Test & Quality Results
- **Phase 16 Suite (`pytest tests\phase16 -q`):** **10 passed, 2 skipped, 0 failed** (`0.33s`, 2 live PG18 skipped when env unset).
- **Isolated Disposable PostgreSQL 18.6 (`NEXUS_RUN_LOCAL_PG_TESTS=1 pytest tests\phase16\test_live_postgres_rls.py -v`):** **2 passed, 0 failed** (`16.81s`).
- **Full Offline Pytest Suite (`pytest -q`, run before updating `test_phase16_rls_and_agent_contracts.py`):** **453 passed, 77 failed, 5 skipped** (`58.03s`).
  - The 77 failures are in older tests (`audit_phase3`, `audit_phase6`, `finn`, `nexus`, `phase8`, `phase9`, `phase11`, `phase14`, `phase15`, `security`, `sherlock`) that assert superseded `risk_analyst`/`business_analyst` permissions (plus `test_profile_store_reads_existing_schema_with_user_jwt_and_rls_headers` asserting `select == "id,role,account_status"` without `"customer_id"`).
- **Ruff (`ruff check src tests`):** `All checks passed!`
- **Mypy (`mypy src`):** `Success: no issues found in 104 source files`
- **Python Compilation (`python -m compileall -q src tests`) & `git diff --check`:** Passed (`0`).

---

## 3. Migration Compatibility & Remaining Security Gaps
- **Migration `0003` Compatibility:** Aligned locally to `admin`-only on raw financial gateway functions; remains **NO-GO** for remote execution.
- **Remaining Gaps:**
  1. 77 legacy tests asserting superseded `risk_analyst`/`business_analyst` permissions need dedicated test-suite migration in a follow-up PR.
  2. Live Supabase Queries 2–8 and the hosted FinSight AI frontend source audit (`https://finsight-ai-1054.ai.studio`) remain pending.
  3. Zero remote Supabase changes, Render changes, commits, or pushes were performed.
