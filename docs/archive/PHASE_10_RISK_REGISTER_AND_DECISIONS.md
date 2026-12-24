# Phase 10 — Risk Register and Architectural Decision Register

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System

---

## 1. Architectural Decision Register

| ID | Topic | Recommended Decision | Alternatives | Security & Ops Impact | User Approval Required? |
|---|---|---|---|---|---|
| **ADR-01** | Separate Render Background Worker | **Yes:** Separate Render Web + Worker connected via Redis queue + Postgres leases | In-process `asyncio.create_task` in Web | Eliminates task loss on web restarts; adds 1 Render service | **Yes** |
| **ADR-02** | PostgreSQL vs Redis Split | **Postgres (`agent_system`)** authoritative; **Redis** ephemeral rate-limit/locks/queue | Redis-only or Postgres-only (`SKIP LOCKED`) | Preserves ACID auditability & fast distributed rate-limiting | **Yes** |
| **ADR-03** | Redis Outage Behavior | **Fail closed (`503`)** for execution locks & expensive endpoints; `/health` unaffected | Fail open | Prevents rate-limit/lock bypass during Redis outage | **Yes** |
| **ADR-04** | Render Redis Provider | **Render Key Value (Managed Redis)** | Upstash Redis (external TLS) | Lowest latency on Render private network; pricing to verify | **Yes** |
| **ADR-05** | Live Financial Actions | **Remain Mock-Only (`MOCK_ADAPTER`)** in Phase 10 | Enable live FinSight mutations | Eliminates real financial loss risk until separate Phase 11 audit | **Yes** |
| **ADR-06** | Supabase Connection Mode | Use **Supabase Connection Pooler** (Transaction/Session) | Direct Postgres connections | Prevents connection exhaustion across Web + Worker pods | **Yes** |
| **ADR-07** | Worker Profile & RLS Access (`HIGH-01`) | Narrow `SECURITY DEFINER` `read_user_profile_status` + `SET LOCAL` scoped claims (zero raw JWTs stored) | Store raw user JWT in DB/Redis | Preserves RLS without credential storage risk | **Yes** |
| **ADR-08** | Provisional RPO / RTO (`LOW-01`) | **RPO <= 5m**, **RTO <= 30m** (Supabase PITR on Pro+ tier + Render; Free tier = daily backup only) | Best-effort daily backups only | Defines measurable DR SLA; requires PITR tier for 5m RPO | **Yes** |
| **ADR-09** | Shared FinSight AI Supabase Project | **Use existing FinSight AI Supabase project** with logical schema separation (`public` = FinSight, `agent_system` = NEXUS). *Supersedes any prior separate `nexus-agent` runtime project option.* | Separate `nexus-agent` Supabase project (superseded for runtime; retained only for isolated destructive `NEXUS_TEST_DATABASE_URL` testing) | Eliminates multi-project auth/ops split while preserving `public` isolation; introduces shared pool, resource, and blast-radius risks | **Approved by User** |

---

## 2. Key Technical Risks & Mitigations

1. **Worker Crash Mid-Execution:** Mitigated by `execution_started` state + `VERIFICATION_REQUIRED` transition (no blind retry).
2. **Stale Permissions on Long-Running Approvals:** Mitigated by live `public.profiles` re-fetch at execution time.
3. **Unverified Provider Pricing/Limits:** Render Key Value & Supabase Pro/PITR pricing/connection limits must be verified on provider dashboards prior to M5 provisioning.
4. **In-Process Single-Worker Current State:** Until M1–M4 are implemented, production multi-worker deployment remains **blocked**.
5. **Shared Connection-Pool Exhaustion:** FinSight AI, NEXUS Web, and NEXUS Worker share the same Supabase Supavisor pooler. Mitigated by `prepare_threshold=None`, strict pool bounds (`database_pool_min_size`/`max_size`), and Supavisor Transaction Pooler (`port 6543`).
6. **FinSight Workload Interference & Free-Plan Resource Limits:** Heavy NEXUS queries, LangGraph checkpoints, or audit writes share CPU, RAM, IOPS, and storage with FinSight (Free-plan limits: 500 MB DB, no PITR, pause/throttling risk). Schema separation does **not** provide infrastructure isolation. Mitigated by indexing, checkpoint pruning, monitoring DB size/connections, and upgrading to Pro before production traffic.
7. **Migration Blast Radius & Schema Permission Mistakes:** A bad migration or overly broad grant could impact FinSight `public`. Mitigated by wrapping migrations in `BEGIN; ... COMMIT;`, targeting `agent_system` exclusively, `REVOKE ALL` from `PUBLIC`/`anon`/`authenticated`, and keeping `agent_system` out of PostgREST.
8. **RLS / Privilege Boundary Failures & Live/Dev Interference:** Mitigated by dedicated least-privilege `nexus_api_role` and `nexus_worker_role` (never `postgres` at runtime), `PERSISTENCE_BACKEND="memory"` in dev, and keeping `NEXUS_TEST_DATABASE_URL` strictly pointed to an isolated test DB (never FinSight).
9. **Shared Backup & Recovery Limitations:** Supabase PITR/backups are project-wide—restoring the project rolls back both `public` and `agent_system`. Mitigated by schema-scoped `pg_dump --schema=agent_system` exports before migrations and DR runbook separation.
