# NEXUS Local Completion Audit

**Assessment date:** 2026-12-14
**Verdict:** **LOCAL DEVELOPMENT READY FOR MEMORY/MOCK MODE; NOT CONTROLLED DEPLOYMENT OR PRODUCTION READY**

## Scope and evidence boundary

This is a repository-only review of the local NEXUS API, orchestration,
FINN/SHERLOCK/ATLAS agents, identity and authorization paths, PostgREST
repository, tests, configuration, and documentation. No `.env` file was read,
no database or external service was contacted, no migration or rollback was
executed, and no deployment or infrastructure change was made.

The worktree already contained extensive Phase 10 changes and untracked
documents, migrations, scripts, and tests. They were preserved. No backup
artifact or credential was created.

## Findings

| ID | Severity | Evidence | Finding and remediation | Status / remaining risk |
|---|---|---|---|---|
| LOCAL-HIGH-01 | HIGH | [`controller.py`](../src/permissions/controller.py); [`tasks.py`](../src/api/v1/tasks.py); [`planner.py`](../src/agents/nexus/planner.py) | A client-provided `customer_id` reached FINN/SHERLOCK while the permission check skipped membership validation when `scoped_customer_ids` was absent. The permission engine now denies every non-admin customer-scoped request unless a trusted server-resolved scope is supplied, and still checks requested IDs against that scope. | **RESOLVED locally.** No server-side case/customer scope resolver exists yet, so affected non-admin customer-specific requests now fail closed. Implement and verify a trusted scope resolver and database RLS before live financial-data access. |
| LOCAL-MED-01 | MEDIUM | [`policies.py`](../src/permissions/policies.py); [`SECURITY_AND_PERMISSION_ARCHITECTURE.md`](./SECURITY_AND_PERMISSION_ARCHITECTURE.md) | Business scope previously allowed per-customer account balances and transaction records, contrary to the documented aggregate/anonymized-data boundary. Those field policies were removed. | **RESOLVED locally.** FINN business-scope access to individual balances/transactions is denied. A verified aggregate FINN data source remains an implementation dependency; do not restore these permissions as a substitute. |
| LOCAL-LOW-01 | LOW | [`supabase_repo.py`](../src/data_access/supabase_repo.py) | Generic PostgREST filters could override the repository's `select` or `limit`, and malformed/non-list responses were converted to an empty success-shaped result. The current profile lookup uses a fixed filter, so no untrusted bypass was verified at its only call site. Reserved filter names are now rejected and malformed response shapes raise an explicit `AppError`. | **RESOLVED locally.** No live PostgREST behavior was tested. |
| LOCAL-LOW-02 | LOW | [`aggregator.py`](../src/validation/aggregator.py) | Empty or entirely failed results previously reported `contains_mock_data=True` despite containing no successful output. The result now derives this flag only from validated outputs. | **RESOLVED locally.** No data-source claim is made when no validated output exists. |
| LOCAL-MED-02 | MEDIUM | [`graph.py`](../src/orchestration/graph.py#L100); [`test_routing_and_roles.py`](../tests/nexus/test_routing_and_roles.py#L88) | A request whose candidates were all denied could be reported as `COMPLETED` despite invoking no sub-agent. This could mislead callers but did not bypass authorization or expose data. | **RESOLVED locally.** Such tasks now return `REJECTED`; mixed-permission and unrelated requests preserve their prior behavior. Regression test added and full suite passes. |
| LOCAL-MED-03 | MEDIUM | [`settings.py`](../src/config/settings.py#L98); [`jwt_verifier.py`](../src/identity/jwt_verifier.py#L71); [`test_auth_jwt.py`](../tests/security/test_auth_jwt.py#L62) | JWT audience configuration could previously be absent, leaving audience checking optional. | **RESOLVED locally.** Missing/malformed configured audience fails closed; JWT `aud` is always verified. Missing, incorrect, and valid audience tests pass. Deployment audience configuration still needs owner verification. |
| LOCAL-HIGH-02 | HIGH | [`tasks.py`](../src/api/v1/tasks.py#L76); [`test_nexus_api.py`](../tests/nexus/test_nexus_api.py#L150) | A queued background task could execute after the owner’s role or account access changed after submission. | **RESOLVED locally.** The owner is re-resolved immediately before execution; user, role, normalized account status, and scope must match. Revoked/changed identity is rejected. An expected-`QUEUED` claim also prevents execution after cancellation. Any future durable worker must repeat this check at its execution boundary. |
| LOCAL-MED-04 | MEDIUM | [`engine.py`](../src/approvals/engine.py#L111); [`test_step5_approval_engine.py`](../tests/phase8/test_step5_approval_engine.py#L160) | Approval visibility and decision authorization needed consistent requester/approver/role/scope enforcement. | **RESOLVED locally.** Only active, role-consistent identities inspect approvals; pending visibility is limited to requester, admin, or catalog-permitted same-scope reviewers; after decision only requester, recorded approver, or admin may inspect. Cross-user and cross-role tests pass. |
| LOCAL-MED-05 | MEDIUM | [`task_store.py`](../src/memory/task_store.py#L62); [`postgres_repos.py`](../src/data_access/postgres_repos.py#L211); [`test_repository_ownership.py`](../tests/security/test_repository_ownership.py) | Repository methods previously relied on HTTP-level ownership checks, allowing a future service caller to bypass them. | **RESOLVED in the repository contracts and implementations.** Reads/updates require an actor ID and apply owner/admin predicates in memory and PostgreSQL repositories. Offline tests pass; live PostgreSQL query execution remains unverified and is owner-gated. |
| LOCAL-MED-06 | MEDIUM | [`supabase_repo.py`](../src/data_access/supabase_repo.py#L148); [`test_resilience_and_recovery.py`](../tests/phase9/resilience/test_resilience_and_recovery.py#L52); [`test_identity_resolution.py`](../tests/security/test_identity_resolution.py#L119) | Profile records needed strict schema, role, and verified-subject validation rather than permissive acceptance. | **RESOLVED locally.** Malformed, duplicate, unexpected-identity, and invalid-role records fail closed. No live PostgREST request was made. |

The prior High finding is resolved locally; no confirmed Critical or
unresolved High code vulnerability remains in the reviewed paths. External
risks remain: live Supabase/JWKS and RLS behavior are unverified, live
PostgreSQL ownership queries were skipped, and customer-specific non-admin
access remains fail-closed until a trusted server scope resolver exists.
Synthetic results do not prove live financial-data integration. See
[`NEXUS_LOCAL_READINESS_REPORT.md`](./NEXUS_LOCAL_READINESS_REPORT.md) for
the current evidence and owner gates.

## Local implementation status

| Area | Local result | Boundary |
|---|---|---|
| NEXUS routing and planning | Deterministic intent classification, role-aware routing, sequential FINN→SHERLOCK investigation ordering, and parallel independent-agent execution are present. | No LLM-based planning is wired into the default orchestrator. |
| FINN | Decimal-based financial calculations and deterministic fixture analysis are covered by tests. | Default data is synthetic; business-scope individual records are denied; no verified live data provider or trusted scope resolver is present. |
| SHERLOCK | Deterministic anomaly/risk scoring and human-review language are covered by tests. | Default data is synthetic; risk customer lookups without server-resolved scope fail closed; results are not proof of fraud. |
| ATLAS | Deterministic merchant and segment aggregation is covered by tests. | Default data is synthetic; no live FinSight source was connected. |
| Identity and permissions | JWT verification/profile-resolution logic, role matrices, field projection, and audit behavior are locally tested. | Supabase/JWKS and RLS behavior were not verified against a live project. |
| PostgREST repository | Resource and field validation, bounded result limit, reserved-filter rejection, and explicit response-shape errors are locally tested with mock transport. | The only production call path reviewed is profile lookup; no live query was issued. |
| Persistence and orchestration lifecycle | Memory persistence and an in-process task workflow are available locally. | PostgreSQL migration remains unauthorized; tasks and LangGraph checkpoints are not durable or distributed. |
| Gemini and FinSight RAG | Typed interfaces and configuration/readiness flags exist. | No concrete Gemini or RAG client/contract is verified or wired by default. |
| Redis and workers | — | No distributed coordination, durable queue, separate worker, or outage/failover evidence. |

## Verification

- Full local test suite: **419 passed, 3 skipped**; the skips are live
  PostgreSQL integration tests. One LangGraph pending-deprecation warning
  remains. Database target variables were unset during the run.
- Focused security-hardening regressions: **109 passed**, one existing
  LangGraph pending-deprecation warning.
- Agent-specific tests: FINN **20 passed**, SHERLOCK **9 passed**, ATLAS
  **14 passed**, NEXUS orchestration/API **13 passed**.
- Ruff: passed for `src` and `tests`.
- Mypy: passed for **100 source files**.
- Focused approval/action/security tests: **16 passed**; focused NEXUS
  routing/API tests: **8 passed**.
- AST scan of test sources: **0** `Settings` constructors missing
  `_env_file=None`; **0** implicit zero-argument `create_app()` calls.
- Loopback smoke test: Uvicorn started on `127.0.0.1` with
  `_env_file=None` settings and memory persistence; health, readiness, and
  OpenAPI returned HTTP 200; the task route was registered; an unauthenticated
  task request returned HTTP 401; graceful lifespan shutdown passed. The
  readiness result is configuration-derived and does not establish downstream
  reachability.
- Final local HTTP checks verified an all-denied ATLAS-only task ends in
  `rejected`; the mock approval flow separately verified admin approval,
  requester execution, `is_mock=true`, and graceful shutdown.
- `git diff --check`: passed.

These are local/offline results only. Three database integration tests were
skipped; there was no live database, Supabase Dashboard, Gemini, RAG, Redis,
or deployment verification.

## Readiness verdicts

- **LOCAL DEVELOPMENT READY:** Yes, for memory persistence and synthetic/mock
  workflows only.
- **CONTROLLED DEPLOYMENT READY:** No. M1 owner gates, database isolation and
  RLS, live identity-provider verification, and deployment controls remain
  incomplete.
- **PRODUCTION READY:** No. Live data providers, durable/distributed task and
  checkpoint handling, external security controls, and production operations
  evidence have not been verified.

## Approval disposition

- **M1 migration authorized:** NO.
- **Database-dependent M2 may begin:** NO; M1 owner gates remain unresolved.
- **Production or staging deployment approved:** NO.
- **Required next external actions:** project owner completes backup, isolated
  restore, Storage-object export, Dashboard Exposed Schemas evidence, fresh
  read-only collision check, shared-project risk acknowledgement, and separate
  exact migration authorization. Only after M1 approval may database-dependent
  M2 RLS/role work be planned and separately authorized.

See [`NEXUS_LOCAL_READINESS_REPORT.md`](./NEXUS_LOCAL_READINESS_REPORT.md)
for local operating readiness and [`PHASE_10_OWNER_APPROVAL_GATE.md`](./PHASE_10_OWNER_APPROVAL_GATE.md)
for the M1 owner conditions.
