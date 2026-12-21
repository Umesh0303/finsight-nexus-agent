# Security Audit Summary

- **JWT & Identity:** Signature, `iss`, `aud`, `exp`, `nbf`, `sub` verified via `SupabaseJWTVerifier`; `public.profiles` fetched via caller JWT (`SupabasePostgRESTRepository`).
- **RBAC & Isolation:** Centralized `PermissionEngine` + `is_task_access_authorized` + `HumanInTheLoopApprovalEngine._can_view_approval` enforce current role/scope and deny cross-user/cross-customer access.
- **SQL & DB Security:** Parameterized SQL and `psycopg.sql.Identifier` used throughout (`src/worker.py`, `src/data_access/postgres_repos.py`); `postgres` and `supabase_admin` blocked at runtime.
- **LLM & RAG Security:** `GeminiLLMClient` wraps untrusted input in `<UNTRUSTED_INPUT>` and validates Pydantic schemas; `HttpFinSightRAGClient` fails closed on 401/403/5xx without synthetic fallback.
- **Action Safety:** Tier-3 actions permanently blocked; all Phase 8/10 executions remain `is_mock=True` / `mock_adapter`.
