# Fast-Track Blockers & Owner Approval Gates

1. **Database Migration & Role Approval Gate:** Owner must review and authorize executing `0001_milestone1_agent_system_core.sql`, `0002_milestone2_runtime_roles_and_rls.sql`, and `0003_milestone3_readonly_data_gateway.sql`, and create login credentials for `nexus_api_role` and `nexus_worker_role` (never `postgres`).
2. **Isolated Test Database (`NEXUS_TEST_DATABASE_URL`):** Required to run the 3 skipped live PostgreSQL tests.
3. **Live Provider Credentials:** `GEMINI_API_KEY`, `FINSIGHT_RAG_API_URL`, and `FINSIGHT_RAG_API_KEY` must be configured in Render/local environment for live LLM & RAG verification.
4. **Render Deployment & Env Approval:** Owner authorization required to commit/push, set `PERSISTENCE_BACKEND=postgres` / `ENABLE_LIVE_AGENT_DATA=true` on Render, and deploy the worker service.
