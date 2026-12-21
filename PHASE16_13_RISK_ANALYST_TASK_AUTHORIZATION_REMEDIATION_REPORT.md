# NEXUS Phase 16.13 — Immediate Risk Analyst Task Authorization Remediation Report

**Date:** 2026-12-19  
**Scope:** Local backend API-boundary remediation for Phase 16.12 Finding F-1 (`RISK_ANALYST` task submission).  
**Final Decision:** **PASS**

---

## 1. Root Cause & Remediation

In Phase 16.12, `AuthorizedAgentUserDep` in [src/api/v1/tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L40-L47) still included `DashboardRole.RISK_ANALYST`, allowing a `risk_analyst` to receive `HTTP 202 Accepted` on `POST /api/v1/agent/tasks` before background orchestration denied all agents under `ROLE_AGENT_SCOPE_MATRIX` ([src/permissions/policies.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/permissions/policies.py#L17-L20)).

### Backend Changes
- **[src/api/v1/tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L40-L47):** Removed `DashboardRole.RISK_ANALYST` from `AuthorizedAgentUserDep`, restricting `/api/v1/agent/tasks*` at the FastAPI dependency boundary to `DashboardRole.ADMIN` and `DashboardRole.BUSINESS_ANALYST`. `RISK_ANALYST` now receives `HTTP 403` (`dashboard_role_not_permitted`) before any task is created, persisted, queued, or scheduled.
- **[src/api/v1/tasks.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/api/v1/tasks.py#L85-L98):** Added `DashboardRole.RISK_ANALYST` explicitly to the background identity-revalidation disallowed-role set alongside `DashboardRole.CUSTOMER` and `DashboardRole.UNASSIGNED`.

---

## 2. Tests Added & Updated

### New Regression Suite
- **[tests/phase16/test_phase16_13_risk_analyst_task_auth.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/phase16/test_phase16_13_risk_analyst_task_auth.py):**
  - `test_risk_analyst_rejected_immediately_without_creating_or_queuing_task`: Verifies `403` (`dashboard_role_not_permitted`), `orchestrator.run_task` call count `== 0`, empty `task_repository._tasks`, empty `background_tasks`, and empty `active_tasks`.
  - `test_denied_roles_receive_403_on_task_submission`: Verifies `risk_analyst` (`dashboard_role_not_permitted`), `customer` (`role_customer_denied`), and `unassigned` (`role_unassigned_denied`) all receive `403`.
  - `test_admin_and_business_analyst_retain_approved_task_access`: Verifies `admin` completes multi-agent tasks and `business_analyst` completes with `ATLAS` only (`FINN` & `SHERLOCK` excluded).
  - `test_background_revalidation_rejects_downgrade_to_risk_analyst`: Verifies background revalidation rejects a mid-flight downgrade to `risk_analyst` (`TaskStatus.REJECTED`) and blocks subsequent polling with `403`.

### Updated Legacy Task-Endpoint Tests (Previously Asserting `202` for `risk_analyst`)
- [tests/nexus/test_nexus_api.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/nexus/test_nexus_api.py)
- [tests/security/test_phase11_rbac_remediation.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/security/test_phase11_rbac_remediation.py)
- [tests/audit_phase3/test_phase3_audit.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/audit_phase3/test_phase3_audit.py)
- [tests/nexus/test_task_observability.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/nexus/test_task_observability.py)
- [tests/phase9/security/test_input_and_api_security.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/phase9/security/test_input_and_api_security.py)
- [tests/phase9/security/test_rate_limiting.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/phase9/security/test_rate_limiting.py)
- [tests/security/test_swagger_and_local_jwt_auth.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/security/test_swagger_and_local_jwt_auth.py)

---

## 3. Verification Results (After Final Edits)

| Check | Command | Result |
|---|---|---|
| Full offline suite | `.venv\Scripts\python.exe -m pytest -q` | **536 passed, 5 skipped** (0 failed) |
| Phase 16 offline suite | `.venv\Scripts\python.exe -m pytest tests\phase16 -q` | **16 passed, 2 skipped** (0 failed) |
| Ruff linter | `.venv\Scripts\ruff.exe check src tests` | **All checks passed!** (exit 0) |
| Mypy type checker | `.venv\Scripts\mypy.exe src` | **Success: no issues found in 104 source files** (exit 0) |
| Python bytecode compile | `.venv\Scripts\python.exe -m compileall -q src tests` | **Passed** (exit 0) |
| Git whitespace / conflict check | `git diff --check` | **Passed** (exit 0) |

---

## 4. Unresolved Issues & Scope Notes

- No remote Supabase grants, RLS policies, roles, functions, or migrations were modified.
- No frontend files were modified; `finsight-ai.zip` was attached separately and remains outside this local backend remediation scope.
- **Final Decision:** **PASS**
