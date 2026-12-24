# NEXUS Local Readiness Report

**Assessment date:** 2026-12-14
**Decision:** **LOCAL DEVELOPMENT READY FOR MEMORY/MOCK MODE; NOT READY FOR CONTROLLED DEPLOYMENT OR PRODUCTION**

## Readiness matrix

| Area | Status | Evidence / limitation |
|---|---|---|
| Local startup | **VERIFIED** | Uvicorn started on `127.0.0.1` with injected memory settings. Health, readiness, and OpenAPI returned HTTP 200; graceful shutdown passed. |
| NEXUS orchestration | **VERIFIED LOCALLY WITH LIMITATIONS** | FINN, SHERLOCK, ATLAS, and relevant multi-agent routing run using synthetic fixtures. A request whose every candidate is denied now ends `rejected`; mixed authorized/denied requests retain partial execution. |
| FINN | **VERIFIED WITH LIMITATIONS** | Decimal calculations and synthetic fixture analysis pass local tests. No live FinSight financial data was queried. |
| SHERLOCK | **VERIFIED WITH LIMITATIONS** | Synthetic anomaly analysis and risk scoring pass tests. Findings are advisory and require human review. |
| ATLAS | **VERIFIED WITH LIMITATIONS** | Synthetic merchant/segment aggregation passes tests. No live FinSight source was used. |
| Authentication and authorization | **LOCALLY VERIFIED / EXTERNAL VERIFICATION BLOCKED** | JWT audience is mandatory at verification; task owners are revalidated before background execution; repository ownership and approval visibility are enforced at service boundaries; profile rows are validated. Local fixtures cover stale-role/status, cross-user, and role-boundary cases. No live Supabase/JWKS or RLS check occurred. |
| API functionality | **VERIFIED LOCALLY WITH LIMITATIONS** | Health/readiness/OpenAPI and task validation were exercised. An isolated mock approval flow returned 403 for an unauthorized action read, 200 for admin approval, then 200 for requester execution; execution reported `is_mock=true`. |
| Local persistence | **VERIFIED FOR MEMORY MODE ONLY** | `PERSISTENCE_BACKEND=memory`; tasks and LangGraph checkpoints are in-process and non-durable. PostgreSQL persistence remains unauthorized and unverified. |
| Repository cleanup | **VERIFIED: NO DELETIONS** | `git ls-files --deleted` returned no entries. No uncertain or user-owned files were removed. |
| External integrations | **NOT VERIFIED** | No Supabase, Gemini, FinSight RAG, Redis, or remote infrastructure was contacted. Default agent data is synthetic. |
| Production readiness | **NOT READY** | Durable workers/checkpoints, distributed rate limiting, live data providers, deployment/operations evidence, and external security controls are not verified. |
| M1 approval gate | **BLOCKED / NOT AUTHORIZED** | Backup/archive verification, isolated restore, separate Storage-object export, Dashboard Exposed Schemas evidence, fresh read-only collision evidence, owner risk acknowledgement, and separate migration authorization remain outstanding. |
| M2 | **BLOCKED** | Do not begin database-dependent M2 until M1 is approved and the owner separately authorizes M2. |

## Local workflow evidence

- **Agent routing:** FINN, SHERLOCK, ATLAS, and justified multi-agent workflows completed with synthetic/mock data. Results are not evidence of live financial analysis.
- **Unauthorized request:** A risk analyst submitted `Compare merchant revenue`; the task API returned HTTP 202, then HTTP 200 status with `rejected`, no selected agents, and the limitation that ATLAS is not authorized. No sub-agent was selected or run.
- **Approval lifecycle:** The NEXUS service pipeline created a pending synthetic approval; a separate admin approval request returned HTTP 200; a separate requester execution returned HTTP 200 with `status=completed` and `is_mock=true`. A non-authorized action read returned HTTP 403. The action proposal is created by the internal service pipeline; there is no standalone public proposal-creation endpoint.
- **Task/API checks:** Local smoke checks returned HTTP 200 for health, readiness, and OpenAPI; HTTP 401 for an unauthenticated task request; HTTP 422 for invalid task input; and HTTP 404 for a cross-user task read. The readiness result is configuration-derived and does not prove downstream health.
- **Synthetic provenance:** Agent fixtures use `synthetic_fixture`; the approval execution used the mock adapter. Do not represent these results as live FinSight analysis or production action execution.

## Security review and remaining risks

The final source review and regressions confirm the five requested hardening areas are implemented. The previously identified local authorization gaps are closed; no confirmed Critical or unresolved High code vulnerability remains in the reviewed paths.

| Finding / status | Evidence | Remediation and remaining risk |
|---|---|---|
| **JWT audience — FIXED** | [`settings.py`](../src/config/settings.py#L98), [`jwt_verifier.py`](../src/identity/jwt_verifier.py#L71), [`test_auth_jwt.py`](../tests/security/test_auth_jwt.py#L62) | Authentication fails closed if the configured audience is missing or malformed, and token audience validation is always enabled. Missing, incorrect, and valid audiences are tested. The deployed Supabase audience value has not been independently verified. |
| **Background identity — FIXED** | [`tasks.py`](../src/api/v1/tasks.py#L76), [`test_nexus_api.py`](../tests/nexus/test_nexus_api.py#L150) | Before execution, the task owner is resolved again and user ID, role, normalized account status, and scope must match. Revoked/changed identity rejects the task; an expected-`QUEUED` claim prevents a cancelled task from starting. Any future durable worker must preserve this check at its execution boundary. |
| **Approval visibility — FIXED** | [`engine.py`](../src/approvals/engine.py#L111), [`test_step5_approval_engine.py`](../tests/phase8/test_step5_approval_engine.py#L160) | Active identities with role-consistent scope are required. Pending approvals are visible only to the requester, admin, or catalog-permitted same-scope reviewer; decided approvals are limited to requester, recorded approver, or admin. Live role/profile data remains externally unverified. |
| **Task repository ownership — FIXED** | [`task_store.py`](../src/memory/task_store.py#L62), [`postgres_repos.py`](../src/data_access/postgres_repos.py#L211), [`test_repository_ownership.py`](../tests/security/test_repository_ownership.py) | Memory and PostgreSQL repository APIs require an actor ID and apply owner/admin predicates to reads and updates. PostgreSQL execution was not performed; the three live-PostgreSQL tests were skipped. Run those only against an approved isolated target before enabling PostgreSQL persistence. |
| **Supabase profile validation — FIXED** | [`supabase_repo.py`](../src/data_access/supabase_repo.py#L148), [`test_resilience_and_recovery.py`](../tests/phase9/resilience/test_resilience_and_recovery.py#L52), [`test_identity_resolution.py`](../tests/security/test_identity_resolution.py#L119) | Profile rows require the exact expected fields, valid role/status values, exactly one record, and an ID matching the verified token subject. Malformed or unexpected records fail closed. No live PostgREST request was made. |
| **All-denied routing status — FIXED** | [`graph.py`](../src/orchestration/graph.py#L100), [`test_routing_and_roles.py`](../tests/nexus/test_routing_and_roles.py#L88) | A request whose candidate agents are all unauthorized ends `rejected`; no denied agent runs. |

Other fail-closed limitations remain: non-admin customer-specific requests require a trusted server-resolved customer scope, which is not yet implemented; business scope cannot read individual account balances or transaction records. An approved aggregate FINN source is absent. Live Supabase/JWKS, database RLS, and role configuration have not been verified.

## Validation results

- Full safe local suite: **419 passed, 3 skipped**, with one existing LangGraph pending-deprecation warning. Database target variables were removed from the test process; the skipped tests require a live PostgreSQL target.
- Focused JWT, profile, repository ownership, background revalidation, approval visibility, agent authorization, and API security regressions: **109 passed**, one existing warning.
- Ruff: **passed** (`ruff check src tests`).
- Mypy: **passed** for **100 source files**.
- `git diff --check`: **passed**.
- Local Uvicorn startup and graceful lifespan shutdown passed in memory mode on loopback. `/api/v1/health`, `/api/v1/ready`, and `/openapi.json` returned HTTP 200; OpenAPI contained the task route; an unauthenticated task request returned HTTP 401.
- Existing synthetic tests cover NEXUS routing to FINN, SHERLOCK, ATLAS, and justified multi-agent workflows; unauthorized-agent rejection; task/approval isolation; approve/reject paths; and mock execution. Results are marked synthetic/mock and are not live financial analysis.
- The task rejection and approval lifecycle tests use local identity/provider fixtures. This is local integration evidence, not live-provider or production-action evidence.

## Safety and approval disposition

- No `.env` file or secret value was read, printed, or used.
- No shared database, Supabase Dashboard, Gemini, RAG, Redis, or other remote infrastructure was contacted or modified.
- No migration or rollback was executed; no backup or restore was performed.
- No files were deleted, and no commit, push, or deployment was performed.
- **Local development:** READY for memory/mock operation only.
- **Controlled deployment:** NOT READY; M1 owner gates and external operational/security evidence remain incomplete.
- **Production:** NOT READY; live integrations, durable/distributed execution, database/RLS, and deployment evidence remain unverified.
- **M1 migration execution remains unauthorized.**
- **Database-dependent M2 remains blocked until M1 approval and separate owner authorization.**
- **Production readiness is not established.**

The M1 owner gates still require a verified full logical backup and checksum, isolated restore, separate Storage-object backup, Dashboard Exposed Schemas evidence, fresh read-only collision evidence, shared-project risk acknowledgement, and explicit migration authorization. This local report is not approval to use live customer data or to execute the migration.
