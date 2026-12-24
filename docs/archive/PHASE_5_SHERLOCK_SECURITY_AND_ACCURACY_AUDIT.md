# FinSight AI — Phase 5 SHERLOCK Security, Accuracy & Integration Audit

**Audit Mode:** Read-Only / Review-Only (no `src/` modifications or commits made)  
**Pre-Phase 5 Git Checkpoint:** `24653a55e590abb369cbaf7bbb58684136a508a7` (`Phase 4 complete - FINN Financial Intelligence Agent`)  
**Phase 5 Status:** Uncommitted working tree changes

---

## 1. Audit Scope & Files Inspected

- [src/agents/sherlock/schemas.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/schemas.py)
- [src/agents/sherlock/detectors.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/detectors.py)
- [src/agents/sherlock/risk_scorer.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/risk_scorer.py)
- [src/agents/sherlock/data_provider.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/data_provider.py)
- [src/agents/sherlock/classifier.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/classifier.py)
- [src/agents/sherlock/agent.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/agent.py)
- [src/agents/nexus/orchestrator.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/nexus/orchestrator.py), `src/permissions/`, `src/tools/gateway.py`

---

## 2. Findings by Severity

### Critical / High
- **None (`0`).**

### Medium (`2`)

1. **`DEFECT-P5-02` (`MEDIUM`) — Uncapped Repeated Indicator Summation Inflates Risk Score & Causes False Positives**
   - *Affected:* `RiskScorer.score` ([src/agents/sherlock/risk_scorer.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/risk_scorer.py#L42-L64)) and pairwise duplicate loop in `AnomalyDetector.detect` ([src/agents/sherlock/detectors.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/detectors.py#L218-L243)).
   - *Root Cause:* `RiskScorer.score` adds the full weight for every `DetectedSignal` instance without a per-`indicator_type` cap, and the duplicate detector emits $\binom{n}{2}$ pairwise signals for $n$ same-merchant/amount transactions.
   - *Reproduction:* 4 legitimate `$5.00` coffee purchases at `02:10–02:25 UTC` at a new merchant generate **14 indicators** (4 `new_or_unusual_merchant` + 4 `unusual_timing` + 1 `high_velocity` + 6 pairwise `potential_duplicate`s) → `risk_score = 100.00 (HIGH)`.
   - *Test Evidence:* Reproduced by `test_audit_defect_repeated_low_severity_indicators_inflate_score_to_high` (`FAILED`: `Decimal('100.00') < Decimal('75.00')`).
   - *Remediation:* Cap score contribution per `indicator_type` (e.g., max 1× weight or capped diminishing weight per type) in `RiskScorer.score`, and group repeated duplicate clusters rather than emitting $\binom{n}{2}$ separate signals.

2. **`DEFECT-P5-01` (`MEDIUM`) — Duplicate `transaction_id` Not Deduplicated Before Velocity Calculation**
   - *Affected:* `AnomalyDetector.normalize_transactions` and `AnomalyDetector.detect` ([src/agents/sherlock/detectors.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/detectors.py#L48-L90)).
   - *Root Cause:* `normalize_transactions` retains duplicate `transaction_id` rows in `valid`, so a duplicate feed row both triggers `potential_duplicate` and inflates `high_velocity` counts. Additionally, `seen_ids` in `detect` only checks `recent_txs`, missing `transaction_id` replays from `baseline_txs`.
   - *Remediation:* Track duplicate `transaction_id`s across the full dataset (flagging `potential_duplicate` once per replayed ID) while excluding exact-ID duplicates from `high_velocity` burst counts.

### Low / Informational (`3`)

3. **`DET-LOW-01` (`LOW`) — Empty Recent Window Falls Back to Self-Comparison:** In `AnomalyDetector.detect` (`detectors.py:134-135`), `if not recent_txs: recent_txs = transactions` causes historical-only datasets to be evaluated as if they were recent.
4. **`TIME-LOW-01` (`LOW`) — UTC Off-Hours False Positives:** `unusual_timing` checks `00:00–05:00 UTC`, which overlaps normal evening hours for non-UTC users (e.g., Americas PST/EST).
5. **`DATA-INFO-01` (`INFORMATIONAL`) — Synthetic Fixtures Active:** `GatewayFraudDataProvider` uses `SyntheticFraudFixtureSource` (`is_mock=True`) until live Supabase `transactions` and `fraud_alerts` schemas are verified.

---

## 3. Security, Detection, Scoring & Integration Review

- **Security & Permissions:** Every data access passes through `ApprovedToolGateway` → `PermissionEngine`. `business_analyst`, `customer`, `unassigned`, cross-customer lookups, and spoofed `AgentExecutionContext`s are denied fail-closed. Zero raw SQL, zero service-role RLS bypass, and zero PII sent to Gemini.
- **Fraud Safety:** All findings carry `evidence_refs`, `RiskAssessment` includes an explicit non-proof disclaimer, and recommendations never include account freezing, card blocking, or transaction reversals.
- **Gemini & Synthetic Provenance:** `FraudIntentClassifier` falls back cleanly on LLM errors; `is_mock=True` and `data_source="synthetic_fixture"` are preserved through `NEXUS` aggregation (`contains_mock_data=True`).
- **NEXUS Integration:** `FinnAgent` and `SherlockAgent` run cleanly together; `MockAtlasAdapter` remains operational.

---

## 4. Test Results & Git Status

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 75 source files`
- **Pytest (`.venv\Scripts\pytest.exe -q`):** **127 collected — 126 passed, 1 failed (`test_audit_defect_repeated_low_severity_indicators_inflate_score_to_high`), 0 skipped**
- **Git Status:** Base commit `24653a55e590abb369cbaf7bbb58684136a508a7` intact; Phase 5 changes remain uncommitted.

---

## 5. Recommended Remediation Order & Final Recommendation

1. Fix `DEFECT-P5-02` (per-type score caps in `RiskScorer.score` + cluster duplicate signals).
2. Fix `DEFECT-P5-01` (prevent duplicate `transaction_id`s from inflating `high_velocity` and detect baseline-to-recent ID replays).
3. Fix `DET-LOW-01` (do not fall back `recent_txs = transactions` when `baseline_txs` is non-empty and recent window has 0 transactions).

**Final Recommendation:** **Ready for remediation** (resolve `DEFECT-P5-02` and `DEFECT-P5-01` before committing Phase 5 and starting Phase 6 — ATLAS).
