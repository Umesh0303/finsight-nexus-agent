# Phase 10 — FinSight AI and FinSight RAG Integration Plan

**Project:** FinSight AI — NEXUS Autonomous Multi-Agent System
**External RAG Endpoint:** `<FINSIGHT_RAG_SERVICE_URL>`
**Core Boundary:** Separate repositories, separate deployments, zero shared DB writes, zero dataset duplication

---

## 1. Service-to-Service & User Identity Propagation

- **Authenticated HTTPS Only:** NEXUS Worker/Sub-agents call FinSight Core and FinSight RAG over TLS with:
  1. `X-Service-Auth` / `Authorization` service credential (`FINSIGHT_RAG_API_KEY` / `FINSIGHT_CORE_API_KEY`) authenticating NEXUS as an authorized service caller.
  2. Propagated `X-Correlation-ID` for end-to-end distributed tracing.
  3. Scoped user/customer context (`customer_id` / `DataScope`) verified **before** dispatch by `PermissionEngine` and `ApprovedToolGateway`.
- **No Permission Bypass:** The RAG service never grants roles, expands customer scope, or triggers Phase 8 actions. Any RAG response is treated as **untrusted external data** and validated through `OutputValidator` (prompt-injection scan + source attribution).

---

## 2. Reliability, Versioning & Validation Contract

- **Timeouts & Retries:** `connect=2.0s`, `read=8.0s`; at most `1` retry with jittered backoff on idempotent `GET`/read queries on `502`/`503`/`504` or `ReadTimeout`; fail fast on `400`/`401`/`403`/`422`.
- **Unverified External RAG Contract Items (`LOW-02`, Verify Before Milestone 6):**
  - Exact retrieval endpoint path(s) on `<FINSIGHT_RAG_SERVICE_URL>`.
  - Exact service authentication header (`Authorization: Bearer` vs `X-API-Key`).
  - Request/response JSON schema, rate-limit headers, and health/readiness endpoint.
  - Do **not** assume any endpoint path or auth mechanism is confirmed until verified against the live RAG service OpenAPI/spec prior to Milestone 6.
- **Response Validation:** Strict Pydantic v2 response schema requiring `source_id`, `document_ref`, `chunk_excerpt`, and `retrieved_at` so every RAG-backed insight carries traceable attribution (`evidence_references`).
- **Graceful Degradation:** If FinSight RAG returns `429`/`5xx` or times out, the calling sub-agent (`FINN` / `SHERLOCK` / `ATLAS`) records an explicit `limitation` without fabricating RAG evidence.
