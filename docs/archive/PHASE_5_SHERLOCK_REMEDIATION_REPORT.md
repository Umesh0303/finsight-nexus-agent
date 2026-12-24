# FinSight AI — Phase 5 SHERLOCK Defect Remediation Report

**Pre-Phase 5 Git Checkpoint:** `24653a55e590abb369cbaf7bbb58684136a508a7` (`Phase 4 complete - FINN Financial Intelligence Agent`)  
**Status:** Remediation Complete & Verified (Uncommitted for Review)

---

## 1. Defects Remediated & Root Causes

### `DEFECT-P5-02` (`MEDIUM`) — Risk Score Inflation from Repeated Indicators
- **Root Cause:** `RiskScorer.score` ([src/agents/sherlock/risk_scorer.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/risk_scorer.py)) added the full weight of every `DetectedSignal` without per-type caps, and `AnomalyDetector.detect` emitted $\binom{n}{2}$ pairwise `potential_duplicate` signals.
- **Fix & Scoring Before/After:**
  - Added `max_contribution_by_type`, `repeat_decay=0.50`, and tiered correlation bonus (`correlation_bonus_high=15.00` when a `high` indicator is present, `correlation_bonus_standard=7.50` for `low`/`medium`-only combinations) to `RiskScoringConfig`.
  - Clustered repeated same-merchant/amount transactions in `AnomalyDetector.detect` into 1 signal per cluster.
  - *Before:* Four `$5.00` off-hours coffee purchases at a new merchant scored `100.00 (HIGH)`.
  - *After:* The same four coffee purchases score `< 75.00` (`ELEVATED`), while genuinely distinct high-risk combinations (`unusual_amount` + `high_velocity` + `new_merchant`) reach `82.00 (HIGH)`.

### `DEFECT-P5-01` (`MEDIUM`) — Duplicate Transaction Records Inflating Velocity
- **Root Cause:** `AnomalyDetector.normalize_transactions` ([src/agents/sherlock/detectors.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/detectors.py)) retained duplicate `transaction_id` rows, inflating `high_velocity` counts and missing baseline-to-recent ID replays.
- **Duplicate Policy & Fix:**
  - Explicit `transaction_id`s are deduplicated across the entire dataset (covering baseline + recent).
  - Exact duplicate IDs are excluded from `valid` (preventing velocity inflation) and flagged once as `dup-id-*` (`medium`).
  - Conflicting duplicate IDs (different amount/currency/merchant) are excluded from `valid` and flagged as `dup-conflict-*` (`high`).
  - Rows with empty/missing `transaction_id` are retained as distinct records (never merged) with an explicit limitation.

### `DET-LOW-01` (`LOW`) — Historical-Only Dataset Self-Comparison
- **Root Cause:** `AnomalyDetector.detect` fell back to `recent_txs = transactions` when `recent_txs` was empty.
- **Fix:** Removed the fallback; when `recent_txs` is empty and `baseline_txs` is non-empty, transaction-level checks are skipped and an explicit limitation is returned.

### `TIME-LOW-01` (`LOW`) — UTC Off-Hours Timezone Assumption
- **Root Cause:** `unusual_timing` checked `tx.occurred_at.hour` (UTC) for all timestamps.
- **Timezone Policy & Fix:** `_parse_timestamp_with_tz` extracts `(utc_dt, local_hour, has_explicit_tz)`. Absolute comparisons use `utc_dt`, while `unusual_timing` uses `local_hour` only when `has_explicit_tz=True`. Naive timestamps lacking timezone info are skipped from off-hours checks with a recorded limitation.

---

## 2. Files Changed

- [src/agents/sherlock/risk_scorer.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/risk_scorer.py)
- [src/agents/sherlock/detectors.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/detectors.py)
- [src/agents/sherlock/agent.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/src/agents/sherlock/agent.py)
- [tests/audit_phase5/test_phase5_audit.py](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/tests/audit_phase5/test_phase5_audit.py)
- [docs/PHASE_5_SHERLOCK_REMEDIATION_REPORT.md](file:///c:/Users/umesh/my%20projects/NEXUS%20agent/docs/PHASE_5_SHERLOCK_REMEDIATION_REPORT.md)

---

## 3. Verification Results

- **Ruff (`.venv\Scripts\ruff.exe check src tests`):** `All checks passed!`
- **Mypy (`.venv\Scripts\mypy.exe src`):** `Success: no issues found in 75 source files`
- **Pytest (`.venv\Scripts\pytest.exe -q`):** **129 passed, 0 failed, 0 skipped in 3.66s** (all Phase 1–5 tests + new regression tests for scoring caps, duplicate IDs, historical-only datasets, and timezone handling).

---

## 4. Remaining Limitations & Readiness

- **Remaining Limitations:** Uses `SyntheticFraudFixtureSource` (`is_mock=True`) until live Supabase `transactions` and `fraud_alerts` schemas are verified.
- **Readiness:** **Ready for final review and Phase 5 commit**, and ready to proceed to **Phase 6 — ATLAS Business Intelligence & Analytics Agent** upon your explicit approval.
