# Phase 13 — Test & Static Analysis Results

**Environment:** Local offline verification (no `.env` secrets exposed; no live DB connections)

| Check | Command | Result | Notes |
|---|---|---|---|
| **Phase 13 M1/M2 Tests** | `.venv\Scripts\pytest.exe tests/phase13/test_phase13_postgres_and_m2_security.py -v` | **6 passed, 0 failed** | Mocked `PostgresDatabase`, UOW, fencing, `0002` SQL verification |
| **Phase 11 RBAC Tests** | `.venv\Scripts\pytest.exe tests/security/test_phase11_rbac_remediation.py -v` | **8 passed, 0 failed** | Role/scope change & approval isolation |
| **Full Offline Suite** | `.venv\Scripts\pytest.exe -q` | **494 passed, 3 skipped, 0 failed** | 3 live DB tests skipped (`NEXUS_TEST_DATABASE_URL` unset) |
| **Ruff** | `.venv\Scripts\ruff.exe check src tests` | **Passed** (`All checks passed!`) | Exit code `0` |
| **Mypy** | `.venv\Scripts\mypy.exe src` | **Passed** (`100 source files`, 0 issues) | Exit code `0` |
| **Python Compile** | `.venv\Scripts\python.exe -m compileall -q src tests` | **Passed** | Exit code `0` |
| **Git Diff Check** | `git diff --check` | **Passed** | Exit code `0` |
