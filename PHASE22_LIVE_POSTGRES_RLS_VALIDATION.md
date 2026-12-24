# Phase 22 — Live PostgreSQL Runtime & RLS Validation Report

**Date:** 2026-12-24  
**Objective:** Validate NEXUS PostgreSQL runtime role separation, `FORCE ROW LEVEL SECURITY`, and transaction-local actor context against Supabase using `nexus_api_login` and `nexus_worker_login`.

---

## 1. Validation Execution Summary

| Check / Category | Status | Details |
| :--- | :--- | :--- |
| Live Supabase Smoke Test (`scripts/phase22_live_postgres_rls_smoke.py`) | **PASSED** | Executed in the interactive PowerShell session (`"status": "PASSED"`, all **12 checks** passed). *(Note: an earlier run in an isolated tool subprocess reported `BLOCKED` because it could not inherit interactive PowerShell env vars.)* |
| Offline Phase 21 & 22 Unit/Security Tests | **PASSED** | `tests/phase22` + `tests/phase21` (`13 passed`, `1 skipped` when run without DSNs in isolated subshell). |
| Static Checks (`ruff`, `mypy`, `git diff --check`) | **PASSED** | Zero lint, type, or diff formatting errors. |

---

## 2. Verified Live Smoke-Test Checks (12/12 PASSED)

1. `api_identity`: Connected as `nexus_api_login` (`rolsuper=false`, `rolbypassrls=false`).
2. `worker_identity`: Connected as `nexus_worker_login` (`rolsuper=false`, `rolbypassrls=false`).
3. `rls_forced_14_tables`: All **14** `agent_system` tables have `relrowsecurity = true` and `relforcerowsecurity = true`.
4. `zero_public_anon_authenticated_grants`: Zero grants for `PUBLIC`, `anon`, or `authenticated` on `agent_system`.
5. `api_task_create_get_and_isolation`: API actor created/retrieved its task; cross-user `get_task` returned `None`.
6. `risk_analyst_task_access`: `risk_analyst` created/retrieved a task with canonical `CUST00009999`.
7. `api_cannot_impersonate_worker`: API pool rejected `claim_next_task` with `PermissionError`.
8. `stale_fencing_check`: `complete_task_with_fencing(..., fencing_token=0)` rejected with `StaleFencingTokenError`.
9. `worker_claim_and_complete`: Worker claimed tasks and completed them with `TaskStatus.COMPLETED`.
10. `missing_actor_context_fail_closed`: `has_table_privilege(..., 'SELECT')` verified `True`, and `SELECT` without actor context returned **0 rows**.
11. `audit_append_only`: `PostgresAuditRepository.append_event` succeeded; runtime roles lack `UPDATE`/`DELETE` and append-only trigger remains active.
12. `disposable_cleanup`: Disposable smoke tasks marked `TaskStatus.CANCELLED` via least-privilege `UPDATE` (no `DELETE` grant needed).

---

## 3. Reproducible Run Command
```powershell
.\.venv\Scripts\python.exe -c "import asyncio, runpy; asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy()); runpy.run_module('scripts.phase22_live_postgres_rls_smoke', run_name='__main__')"
```
