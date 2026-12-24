# Phase 10 — Test Isolation & Connection Budget Remediation Report

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Scope:** Remediation of `MED-VER-01` (Supabase Project-Ref Isolation) and `MED-VER-02` (Aggregate DB Connection Budget)
**Audit Verdict:** **REMEDIATION VERIFIED (LOCAL/OFFLINE GATES PASS; `HIGH-VER-01` MANUAL BACKUP & `HIGH-SHARED-01` MILESTONE 2 ROLES REMAIN)**

---

## 1. `MED-VER-01` — Supabase Project Identity Validation (`src/data_access/test_safety.py`)

- **Project-Ref Extraction (`extract_supabase_project_ref`, `src/data_access/test_safety.py#L43-L61`):**
  - Extracts normalized `<project_ref>` from direct hosts (`^db\.([a-z0-9-]{4,63})\.supabase\.co$`) and transaction/session pooler usernames (`^[^.]+\.([a-z0-9-]{4,63})$` on `*.pooler.supabase.com` / `*.pooler.supabase.co`).
- **Fail-Closed Enforcement (`validate_isolated_test_target`, `src/data_access/test_safety.py#L64-L185`):**
  1. Rejects invalid/missing DSN schemes (`postgresql`, `postgres`) and missing hostname/db name (`L94-L103`).
  2. Rejects any DSN whose extracted `test_project_ref` matches `blocked_project_refs` (`L106-L111`) or matches `app_dsn`'s extracted `app_project_ref` (`L113-L125`) — **before** `allowed_hosts` is evaluated, so host allowlisting can never override a project-reference collision (including direct-vs-pooler and session-vs-transaction pooler DSNs).
  3. Rejects ambiguous/unparseable remote Supabase DSNs missing a valid project reference (`L170-L174`).
  4. Preserves localhost testing (`localhost`, `127.0.0.1`, `::1`).
- **Fixture Wiring (`tests/phase10/test_milestone1_postgres_persistence.py#L95-L114`):**
  - `pg_db` passes `app_dsn` and `blocked_project_refs` (`NEXUS_BLOCKED_PROD_PROJECT_REFS`) into `validate_isolated_test_target` before `PostgresDatabase(settings)` or `db.open()`.
- **Regression Coverage (`tests/phase10/test_test_safety_hardening.py`):**
  - Covers direct-vs-pooler same-project rejection, session-vs-transaction pooler same-project rejection, different project-ref acceptance, missing project-ref rejection, malformed DSN rejection, `blocked_project_refs` rejection, same-DSN rejection, empty allowlist/blocklist rejection, and localhost preservation.

---

## 2. `MED-VER-02` — Aggregate Database Connection Budget (`src/config/settings.py`, `src/data_access/db.py`)

- **Formula & Global Budget (`Settings.total_nexus_db_connections`, `src/config/settings.py#L113-L133`):**
  $$\text{Total} = (\text{api\_instances} \times \text{api\_workers} \times \text{database\_pool\_max\_size}) + (\text{worker\_instances} \times \text{worker\_database\_pool\_max\_size}) + \text{aux\_database\_pool\_connections}$$
  - **Defaults:** `api_instances=1`, `api_workers=1`, `database_pool_max_size=5`, `worker_instances=1`, `worker_database_pool_max_size=5`, `aux_database_pool_connections=2` -> `12 <= nexus_max_total_db_connections (15)`.
  - **Fail-Closed Validation:** `validate_security_invariants` (`src/config/settings.py#L105-L124`) rejects configurations where `min_size > max_size`, `min_size > worker_database_pool_max_size`, or `total_nexus_db_connections() > nexus_max_total_db_connections`.
- **Role-Aware Pool Initialization (`PostgresDatabase.__init__`, `src/data_access/db.py#L46-L70`):**
  - Accepts `role: Literal["api", "worker"] = "api"` and selects `worker_database_pool_max_size` vs `database_pool_max_size` while preserving `prepare_threshold=None`, `connect_timeout`, and `options` (`statement_timeout`, `lock_timeout`).
- **Tests (`tests/phase10/test_db_pool_safeguards.py`):**
  - Verifies default budget (`12 <= 15`), valid scaled combinations, fail-closed `ValidationError` on budget overrun, and `role="api"` vs `role="worker"` pool sizing.

---

## 3. Verification & Test Results

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 100 source files`
- **Targeted Phase 10 Tests (`.venv\Scripts\pytest.exe -q tests/phase10`):** `26 passed, 3 skipped, 3 warnings in 30.23s`
- **Full Non-Destructive Pytest Suite (`.venv\Scripts\pytest.exe -q`):** `1 failed, 378 passed, 3 skipped, 3 warnings in 36.51s`
  - **Skipped (3):** Live PostgreSQL integration tests in `tests/phase10/test_milestone1_postgres_persistence.py` (`NEXUS_TEST_DATABASE_URL` unset).
  - **Unrelated Phase 9 Failure (1):** `tests/phase9/security/test_http_security_and_log_redaction.py::TestAuthenticatedHTTPSecurity::test_http_unauthorized_approval_rejection_and_execution_denied` failed with `proposal_expired` because that Phase 9 test pairs a hardcoded `_NOW` seed (`expires_at=_NOW + timedelta(hours=12)` at line 112) with `now=datetime.now(UTC)` (line 253), and current wall-clock time (`2026-12-14T08:27Z`) passed `_NOW + 12h`.
- **`git diff --check -- src tests`:** Exited with code `0`.
- **Secret Scan:** `0` credential matches across `src/`, `tests/`, `migrations/`, `scripts/`, and `docs/`.

---

## 4. Remaining Findings

- **`HIGH-VER-01` (Manual Pre-M1 Gate):** Full FinSight logical backup (`pg_dump`) or verified Pro+ Dashboard snapshot + PostgREST `pgrst.db_schemas` exclusion check remain required manually before Milestone 1 execution.
- **`HIGH-SHARED-01` (Milestone 2 Gate):** `PERSISTENCE_BACKEND` remains `"memory"`; Milestone 2 least-privilege roles and RLS remain required before runtime PostgreSQL use.
- **Unrelated Phase 9 Test Clock Sensitivity:** `tests/phase9/security/test_http_security_and_log_redaction.py#L112,L253` uses a hardcoded `_NOW` against live `datetime.now(UTC)` (left untouched per scope).
