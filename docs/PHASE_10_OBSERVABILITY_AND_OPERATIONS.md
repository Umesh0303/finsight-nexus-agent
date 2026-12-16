# Phase 10 — Observability and Operations Plan

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**Scope:** Structured logging, correlation tracing, metrics, dashboards, and security/operational alerting

---

## 1. Telemetry & Log Redaction Standards

- **Structured Logs (`src/config/logging.py`, `src/api/middleware.py`):** JSON `structlog` with mandatory `correlation_id`, `service`, `environment`, `method`, `path`, `status_code`, and `duration_ms`.
- **Strict Redaction:** `sanitize_audit_metadata` (`src/audit/models.py`) + Pydantic `SecretStr` ensure Bearer JWTs, API keys, passwords, and raw PII/financial parameters are **never** emitted to logs or metrics labels.
- **Metrics Collected:**
  - HTTP RPS, status codes (`2xx`/`4xx`/`5xx`/`429`), `p50`/`p95`/`p99` latency.
  - Task queue depth, worker active leases, task completion/failure/cancellation counts.
  - Sub-agent (`FINN`, `SHERLOCK`, `ATLAS`) latency, partial-failure rate, and `OutputValidator` security-issue count.
  - Phase 8 approval counts, expiration rate, execution latency, and verification outcomes (`VERIFIED`/`FAILED`/`AMBIGUOUS`).
  - External dependency latency/error rates (Supabase PostgREST, Redis, Gemini, FinSight RAG) and DB/Redis pool saturation.

---

## 2. Operational & Security Alert Thresholds

| Alert | Trigger Condition (Provisional) | Severity |
|---|---|---|
| Auth / Authorization Spike | `401` or `403` rate > 20/min or repeated `PERMISSION_VIOLATION` | High (Security) |
| Rate-Limit Abuse | `429` bursts > 50/min per IP/token | Medium (Security) |
| Database / Redis Outage | Health/readiness probe fails or pool errors > 3 consecutive checks | Critical |
| Worker Crash / Stuck Tasks | Active task lease expired > 120s without heartbeat | High |
| Verification Failure | Any `VerificationStatus.FAILED` or `verification_persistence_failed` | High |
| API Latency / 5xx Surge | `5xx` > 1% or `/tasks` `p95` > 1,000 ms over 5m | High |
| Unusual Resource Growth | RSS memory > 80% of Render instance limit | Medium |
