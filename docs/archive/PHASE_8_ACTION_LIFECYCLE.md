# PHASE 8 — ACTION LIFECYCLE SPECIFICATION

**Status:** Design & Planning Only  
**Task Integration:** Extends `TaskStatus` (`awaiting_approval`, `completed`, `failed`, `rejected`, `cancelled` in `src/schemas/tasks.py`) with granular per-action lifecycle states.

---

## 1. Action States (`ActionStatus`)

| State | Terminal? | Meaning |
|---|---|---|
| `pending_approval` | No | Proposal validated by `PolicyEvaluator` and queued for human decision. |
| `approved` | No | Authorized human approved the exact `payload_hash` before `expires_at_utc`. Ready for execution. |
| `rejected` | **Yes** | Authorized human rejected the proposal. Execution permanently blocked. |
| `expired` | **Yes** | `expires_at_utc` passed before approval (or before execution dispatch). |
| `cancelled` | **Yes** | Cancelled by requester or `admin` while in `pending_approval` or `approved` (pre-execution). |
| `executing` | No | Execution lock acquired; pre-execution revalidation passed; adapter currently running. |
| `completed` | **Yes** | Adapter succeeded AND `VerificationEngine` confirmed all `verification_criteria`. |
| `failed` | **Yes** | Pre-execution check, adapter invocation, timeout, or cancellation caused execution failure. |
| `verification_required` | No (Manual Resolution) | Adapter returned, but `VerificationEngine` detected missing/ambiguous post-execution state. Requires human review before closing. |

---

## 2. State Transition Diagram

```text
                     [PolicyEvaluator passes]
                                │
                                ▼
                       pending_approval
                 ┌──────┬───────┼───────┐
                 │      │       │       │
        (reject) │      │(expire)│(cancel)│ (approve + hash match + SoD)
                 ▼      ▼       ▼       ▼
             rejected expired cancelled approved
                                        ├──► expired (if TTL lapses before execute)
                                        ├──► cancelled (if cancelled before execute)
                                        │
                                        │ (execute + revalidate + lock)
                                        ▼
                                    executing
                         ┌──────────────┼──────────────┐
                         │              │              │
              (verify OK)│    (error /  │  (ambiguous  │
                         │     timeout) │   post-check)│
                         ▼              ▼              ▼
                     completed        failed   verification_required
```

---

## 3. Transition Rules & Error Handling

1. **Atomic State Transitions:** All state changes use optimistic/locked transitions in `ApprovalRepository` so concurrent `approve` + `cancel` or duplicate `execute` calls cannot race.
2. **Expiration Enforcement:** Both `ApprovalEngine.approve()` and `ExecutionEngine.execute()` check `datetime.now(UTC) < proposal.expires_at_utc` **before** transitioning state. If expired, the proposal transitions to `expired` and returns HTTP `409 Conflict` (or `410 Gone` per API convention).
3. **Payload Tamper Detection:** If the stored `payload` recomputes to a different SHA-256 hash than `proposal.payload_hash` or `approval.approved_payload_hash`, execution is aborted, the action transitions to `failed`, and a high-severity `AuditEvent` is emitted.
4. **Cancellation During Execution:** If `asyncio.CancelledError` occurs while `executing`, the engine performs cleanup, releases the execution lock, marks the action `failed` with `cancellation_during_execution`, and re-raises `CancelledError` (consistent with Phase 3/7 cancellation rules).
5. **Verification Discrepancies (`verification_required`):** If an adapter succeeds (e.g., returns a case ID) but `VerificationEngine` cannot confirm the record or detects mismatched attributes, the action is **never** marked `completed`. It transitions to `verification_required` so a human analyst can inspect the partial side effect.
6. **Parent Task Status Sync:**
   - When NEXUS creates `pending_approval` actions, the parent task transitions to `TaskStatus.AWAITING_APPROVAL`.
   - When all actions reach terminal `completed`, `rejected`, `cancelled`, or `expired` states, the task state updates accordingly (`completed` if executed, `rejected` if all rejected, `failed` if execution failed).
