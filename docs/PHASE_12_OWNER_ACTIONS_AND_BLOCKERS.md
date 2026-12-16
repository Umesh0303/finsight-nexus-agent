# Phase 12 — Owner Actions, Approvals & Blockers

---

## 1. Mandatory Owner Actions Before Live Integration

| # | Gate / Action | Unblocks | Status |
|---|---|---|---|
| 1 | **Swagger Live JWT Test:** Authorize with a genuine Supabase user `access_token` at `http://127.0.0.1:8000/docs` and execute `GET /api/v1/audit/logs` to confirm live JWT + `public.profiles` RLS lookup. | Live Auth Verification | **BLOCKED (Owner Action)** |
| 2 | **Isolated Test DB (`NEXUS_TEST_DATABASE_URL`):** Provision an isolated PostgreSQL test database/schema (`agent_system_test*`) never pointing at the live app DB. | M1 Live DB Tests (3 skipped) | **BLOCKED (Owner Action)** |
| 3 | **M1 Backup & Migration Approval:** Execute `scripts/db/backup_agent_system.ps1` / verify hash & isolated restore, run `scripts/db/pre_migration_collision_check.sql`, and explicitly authorize `0001_milestone1_agent_system_core.sql`. | M1 & M2 | **BLOCKED (Owner Approval)** |
| 4 | **Least-Privilege Runtime Role & RLS Approval:** Authorize creation of a non-`postgres` application runtime role, RLS policies, and `read_user_profile_status` RPC in Supabase. | M2, M4 | **BLOCKED (Owner Approval)** |
| 5 | **Redis Provisioning & Cost Approval:** Approve Render Key Value Redis (or equivalent) tier and connection limits. | M3, M5 | **BLOCKED (Owner Approval)** |
| 6 | **Gemini API Key & Quota Policy:** Supply/confirm `GEMINI_API_KEY` and model usage/rate-limit budgets for staging. | M6 | **BLOCKED (Owner Credentials)** |
| 7 | **FinSight RAG API Contract & Key:** Confirm `/api/v1/chat` request/response schema, auth header contract, and `FINSIGHT_RAG_API_KEY` for `<FINSIGHT_RAG_SERVICE_URL>`. | M6 | **BLOCKED (Owner Contract/Key)** |
| 8 | **Render Multi-Service Authorization:** Approve Render Web Service + Background Worker + Redis topology and staging secrets. | M5, M7, M8 | **BLOCKED (Owner Approval)** |

---

## 2. Hard Prohibitions (Non-Negotiable)

- Never use the privileged `postgres` account as the application runtime role.
- Never use the live application database for `NEXUS_TEST_DATABASE_URL` tests.
- Never trust client-supplied roles, `user_id`, `customer_id`, or agent names.
- Never allow FINN/Gemini to fabricate financial figures (deterministic `Decimal` calculations only).
- Never allow NEXUS to bypass FinSight RAG user/customer authorization.
