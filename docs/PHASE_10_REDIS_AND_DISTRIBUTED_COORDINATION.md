# Phase 10 — Redis and Distributed Coordination Architecture

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Scope:** Distributed rate limiting, locks, task dispatch, failure handling, and Render Redis comparison

---

## 1. Authoritative Data Split: PostgreSQL vs Redis

| Concern | PostgreSQL (`agent_system`) | Redis |
|---|---|---|
| Tasks, Plans, Results, Checkpoints | **Authoritative durable record** | Ephemeral job-queue notification (`task_id` only) |
| Proposals, Approvals, Decisions | **Authoritative durable record** | Short-lived lock (`lock:approval:{action_id}`) |
| Executions, Verifications, Audit Logs | **Authoritative durable record** | Short-lived lock (`lock:exec:{action_id}`) |
| HTTP Rate Limiting | Not stored in DB | **Sliding-window counters** (`rl:{tier}:{key}`) |
| Read-Through Caching | Authoritative `public.profiles` | Optional short-TTL (<= 30s) non-sensitive metadata only; **never cache authorization decisions across role changes** |

---

## 2. Key Naming, TTLs & Distributed Lock Safety

- **Key Prefix:** `nexus:{env}:` (e.g. `nexus:staging:rl:expensive:tok:<sha256[:16]>`, `nexus:prod:lock:exec:<action_id>`, `nexus:prod:queue:tasks`).
- **Rate Limiting (`RedisRateLimiter`):** Atomic Lua script (`ZREMRANGEBYSCORE` + `ZCARD` + `ZADD` + `PEXPIRE`) replacing `InMemoryRateLimiter` across multiple web workers, with TTL = `rate_limit_window_seconds + 5s`.
- **Distributed Locks & Monotonic Fencing Tokens (`MED-01`):**
  - Lock acquisition atomically increments a monotonic counter (`INCR nexus:{env}:fencing:{resource_key}`) and executes `SET key owner_token NX PX 30000` (30s lease), returning `(acquired, owner_token, fencing_token)`.
  - Long-running tasks renew the lease every `10s` via Lua compare-and-expire (`PEXPIRE` only if `GET == owner_token`); expired locks are reclaimed safely.
  - Release uses an atomic Lua compare-and-delete script (`if redis.call("get", KEYS[1]) == ARGV[1] then return redis.call("del", KEYS[1]) else return 0 end`) so an expired lock is never released by a stale worker.
  - **PostgreSQL Authority:** Workers pass `fencing_token` to PostgreSQL `UnitOfWork` writes (`WHERE fencing_token <= $ft` / `version = $v` under `SELECT ... FOR UPDATE`) so a stalled worker whose Redis lease expired cannot commit stale state. Redis locks are strictly advisory and never the sole correctness mechanism.

---

## 3. Outage & Reconnection Handling

- **Exponential Backoff & Health Check:** Async `redis.asyncio` pool with `socket_timeout=2.0s`, `socket_connect_timeout=2.0s`, `health_check_interval=30s`.
- **Redis Outage Behavior (Explicit Policy):**
  - **Approval/Execution Locks:** **Fail closed** (`503 Service Unavailable`) if Redis is unreachable for distributed execution locking, or fall back only when single-worker mode is explicitly configured.
  - **HTTP Rate Limiting:** Configurable `rate_limit_fail_open: bool` (recommended `False` / fail-closed `503` on expensive `/tasks` & `/execute` endpoints in production; `True` with local fallback for `/health`).
- **Network Security:** TLS (`rediss://`) with AUTH password, private Render internal network where supported.

---

## 4. Render Redis Options Comparison (Verify Pricing Before Provisioning)

- **Render Key Value (Managed Redis):** Native Render private-network integration, zero external VPC egress, simple `REDIS_URL` injection. **Recommended** for staging and initial production.
- **Upstash Redis (External Serverless):** TLS-only REST/TCP, pay-per-request, higher network latency from Render region. Suitable fallback if multi-region serverless is needed later.
*(Pricing and exact memory/connection tiers on Render Key Value must be verified on Render's current plan page prior to provisioning.)*
