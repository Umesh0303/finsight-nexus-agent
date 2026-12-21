"""Deterministic anomaly and fraud-indicator detectors for SHERLOCK."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from src.agents.finn.analyzers import parse_decimal_safe


@dataclass(frozen=True, slots=True)
class DetectorThresholds:
    """Configurable thresholds for deterministic anomaly detection."""

    amount_multiplier: Decimal = Decimal("3.0")
    min_unusual_amount: Decimal = Decimal("500.00")
    velocity_window_minutes: int = 60
    velocity_max_count: int = 3
    duplicate_window_minutes: int = 10
    unusual_hour_start_local: int = 0
    unusual_hour_end_local: int = 5


@dataclass(frozen=True, slots=True)
class ValidatedTx:
    """Normalized transaction record for SHERLOCK anomaly analysis."""

    tx_id: str
    merchant_id: str
    category: str
    amount: Decimal
    currency: str
    occurred_at: datetime
    status: str
    local_hour: int | None = None
    has_explicit_tz: bool = False


@dataclass(frozen=True, slots=True)
class DetectedSignal:
    """Raw anomaly signal produced by a detector before risk scoring."""

    indicator_id: str
    indicator_type: str
    severity: str  # "low" | "medium" | "high"
    description: str
    evidence_refs: list[str]
    related_tx_ids: list[str]


def _parse_timestamp_with_tz(raw: Any) -> tuple[datetime | None, int | None, bool]:
    """Parse timestamp into (utc_dt, local_hour_if_tz_known, has_explicit_tz)."""
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return raw.replace(tzinfo=UTC), None, False
        return raw.astimezone(UTC), raw.hour, True

    if not isinstance(raw, str) or not raw.strip():
        return None, None, False

    text = raw.strip()
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None, None, False

    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC), None, False
    return dt.astimezone(UTC), dt.hour, True


class AnomalyDetector:
    """Runs deterministic, explainable anomaly checks on authorized transactions."""

    def __init__(self, thresholds: DetectorThresholds | None = None) -> None:
        self._t = thresholds or DetectorThresholds()

    def normalize_transactions(
        self,
        raw_transactions: list[dict[str, Any]],
        *,
        duplicate_signals_out: list[DetectedSignal] | None = None,
        data_source: str = "synthetic_fixture",
    ) -> tuple[list[ValidatedTx], str | None, list[str]]:
        """Validate timestamps, deduplicate explicit transaction_ids, and isolate currency."""
        valid: list[ValidatedTx] = []
        seen_by_id: dict[str, ValidatedTx] = {}
        exact_dup_ids: list[str] = []
        conflict_dup_ids: list[str] = []
        limitations: list[str] = []
        skipped = 0
        missing_tz_count = 0
        missing_id_count = 0

        for idx, row in enumerate(raw_transactions):
            amt = parse_decimal_safe(row.get("amount"))
            currency_raw = row.get("currency")
            currency = str(currency_raw).strip().upper() if currency_raw else ""
            occurred_utc, local_hour, has_tz = _parse_timestamp_with_tz(
                row.get("timestamp") or row.get("occurred_at")
            )
            if amt is None or not currency or len(currency) != 3 or occurred_utc is None:
                skipped += 1
                continue

            if not has_tz:
                missing_tz_count += 1

            raw_id = row.get("transaction_id")
            explicit_id = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else ""
            if not explicit_id:
                missing_id_count += 1
            tx_id = explicit_id or f"anon-row-{idx}"
            merchant_id = str(row.get("merchant_id") or "unknown").strip()
            category = str(row.get("category") or "uncategorized").strip().lower()
            status = str(row.get("status") or "settled").strip().lower()

            candidate = ValidatedTx(
                tx_id=tx_id,
                merchant_id=merchant_id,
                category=category,
                amount=abs(amt),
                currency=currency,
                occurred_at=occurred_utc,
                status=status,
                local_hour=local_hour,
                has_explicit_tz=has_tz,
            )

            if explicit_id:
                first = seen_by_id.get(explicit_id)
                if first is not None:
                    is_conflicting = (
                        first.amount != candidate.amount
                        or first.currency != candidate.currency
                        or first.merchant_id != candidate.merchant_id
                    )
                    if is_conflicting:
                        conflict_dup_ids.append(explicit_id)
                        if duplicate_signals_out is not None:
                            duplicate_signals_out.append(
                                DetectedSignal(
                                    indicator_id=f"dup-conflict-{explicit_id}",
                                    indicator_type="potential_duplicate",
                                    severity="high",
                                    description=(
                                        f"Conflicting duplicate transaction_id '{explicit_id}' "
                                        f"({first.currency} {first.amount} vs "
                                        f"{candidate.currency} {candidate.amount})."
                                    ),
                                    evidence_refs=[f"sherlock://{data_source}/tx/{explicit_id}"],
                                    related_tx_ids=[explicit_id],
                                )
                            )
                    else:
                        exact_dup_ids.append(explicit_id)
                        if duplicate_signals_out is not None:
                            duplicate_signals_out.append(
                                DetectedSignal(
                                    indicator_id=f"dup-id-{explicit_id}",
                                    indicator_type="potential_duplicate",
                                    severity="medium",
                                    description=(
                                        f"Repeated transaction_id '{explicit_id}' observed "
                                        "(deduplicated from velocity counts)."
                                    ),
                                    evidence_refs=[f"sherlock://{data_source}/tx/{explicit_id}"],
                                    related_tx_ids=[explicit_id],
                                )
                            )
                    # Do not add duplicate ID rows to valid list (prevents velocity inflation)
                    continue
                seen_by_id[explicit_id] = candidate

            valid.append(candidate)

        if skipped > 0:
            limitations.append(
                f"Excluded {skipped} transaction(s) with missing or invalid amount, "
                "currency, or timestamp."
            )
        if exact_dup_ids:
            limitations.append(
                f"Deduplicated {len(exact_dup_ids)} repeated transaction_id record(s): "
                f"{', '.join(exact_dup_ids[:5])}."
            )
        if conflict_dup_ids:
            limitations.append(
                f"Excluded {len(conflict_dup_ids)} conflicting duplicate transaction_id "
                f"record(s): {', '.join(conflict_dup_ids[:5])}."
            )
        if missing_id_count > 0:
            limitations.append(
                f"{missing_id_count} transaction(s) lacked an explicit transaction_id and "
                "were retained as distinct records."
            )
        if missing_tz_count > 0:
            limitations.append(
                f"Skipped local-time off-hours check for {missing_tz_count} transaction(s) "
                "lacking explicit timezone information."
            )

        if not valid:
            return [], None, limitations

        counts: dict[str, int] = defaultdict(int)
        for tx in valid:
            counts[tx.currency] += 1
        currencies = sorted(counts.keys())
        if len(currencies) == 1:
            return sorted(valid, key=lambda t: t.occurred_at), currencies[0], limitations

        primary = max(currencies, key=lambda c: (counts[c], c))
        filtered = [t for t in valid if t.currency == primary]
        others = [c for c in currencies if c != primary]
        limitations.append(
            f"Multiple currencies detected ({', '.join(currencies)}); "
            f"analyzed '{primary}' only and excluded {', '.join(others)} without FX conversion."
        )
        return sorted(filtered, key=lambda t: t.occurred_at), primary, limitations

    def detect(
        self,
        *,
        transactions: list[ValidatedTx],
        alerts: list[dict[str, Any]],
        baseline_cutoff: datetime,
        data_source: str,
        duplicate_signals: list[DetectedSignal] | None = None,
    ) -> tuple[list[DetectedSignal], list[str]]:
        """Run all deterministic anomaly detectors and return signals + limitations."""
        signals: list[DetectedSignal] = list(duplicate_signals or [])
        limitations: list[str] = []

        if not transactions and not alerts and not signals:
            limitations.append(
                "No transaction history or fraud alerts available; "
                "cannot confirm normal or anomalous activity."
            )
            return signals, limitations

        baseline_txs = [t for t in transactions if t.occurred_at < baseline_cutoff]
        recent_txs = [t for t in transactions if t.occurred_at >= baseline_cutoff]

        if not recent_txs and baseline_txs:
            limitations.append(
                "No transactions found in the recent analysis window; "
                "recent anomaly checks were skipped."
            )

        # 1. Baseline comparison: unusual amount & new merchant (only on recent_txs)
        if recent_txs:
            if baseline_txs:
                baseline_avg = sum((t.amount for t in baseline_txs), Decimal("0")) / Decimal(
                    len(baseline_txs)
                )
                baseline_merchants = {t.merchant_id for t in baseline_txs}

                for tx in recent_txs:
                    if (
                        baseline_avg > Decimal("0")
                        and tx.amount >= baseline_avg * self._t.amount_multiplier
                        and tx.amount >= self._t.min_unusual_amount
                    ):
                        signals.append(
                            DetectedSignal(
                                indicator_id=f"amt-{tx.tx_id}",
                                indicator_type="unusual_amount",
                                severity="high",
                                description=(
                                    f"Transaction {tx.tx_id} ({tx.currency} {tx.amount}) "
                                    f"is >= {self._t.amount_multiplier}x baseline average "
                                    f"({baseline_avg:.2f})."
                                ),
                                evidence_refs=[f"sherlock://{data_source}/tx/{tx.tx_id}"],
                                related_tx_ids=[tx.tx_id],
                            )
                        )
                    if tx.merchant_id != "unknown" and tx.merchant_id not in baseline_merchants:
                        signals.append(
                            DetectedSignal(
                                indicator_id=f"merch-{tx.tx_id}",
                                indicator_type="new_or_unusual_merchant",
                                severity="low",
                                description=(
                                    f"Transaction {tx.tx_id} involves merchant '{tx.merchant_id}' "
                                    "not observed in prior customer baseline."
                                ),
                                evidence_refs=[f"sherlock://{data_source}/tx/{tx.tx_id}"],
                                related_tx_ids=[tx.tx_id],
                            )
                        )
            else:
                limitations.append(
                    "No historical baseline transactions before cutoff; "
                    "baseline amount and new-merchant comparisons were skipped."
                )

            # 2. High velocity detection (sliding window over deduplicated recent_txs)
            vel_window = timedelta(minutes=self._t.velocity_window_minutes)
            for idx, tx in enumerate(recent_txs):
                burst = [
                    other
                    for other in recent_txs[idx:]
                    if other.occurred_at - tx.occurred_at <= vel_window
                ]
                if len(burst) > self._t.velocity_max_count:
                    burst_ids = [b.tx_id for b in burst]
                    signals.append(
                        DetectedSignal(
                            indicator_id=f"vel-{tx.tx_id}",
                            indicator_type="high_velocity",
                            severity="medium",
                            description=(
                                f"Detected {len(burst)} transactions within "
                                f"{self._t.velocity_window_minutes} minutes starting at {tx.tx_id}."
                            ),
                            evidence_refs=[
                                f"sherlock://{data_source}/tx/{tid}" for tid in burst_ids
                            ],
                            related_tx_ids=burst_ids,
                        )
                    )
                    break

            # 3. Clustered potential duplicate detection (same merchant/amount/currency in window)
            dup_window = timedelta(minutes=self._t.duplicate_window_minutes)
            clustered_tx_ids: set[str] = set()
            for idx, tx in enumerate(recent_txs):
                if tx.tx_id in clustered_tx_ids:
                    continue
                cluster = [tx]
                for nxt in recent_txs[idx + 1 :]:
                    if nxt.occurred_at - tx.occurred_at > dup_window:
                        break
                    if (
                        nxt.merchant_id == tx.merchant_id
                        and nxt.amount == tx.amount
                        and nxt.currency == tx.currency
                        and nxt.tx_id != tx.tx_id
                    ):
                        cluster.append(nxt)
                if len(cluster) > 1:
                    c_ids = [c.tx_id for c in cluster]
                    clustered_tx_ids.update(c_ids)
                    signals.append(
                        DetectedSignal(
                            indicator_id=f"dup-cluster-{tx.tx_id}",
                            indicator_type="potential_duplicate",
                            severity="medium",
                            description=(
                                f"Repeated {tx.currency} {tx.amount} transaction ({len(cluster)}x) "
                                f"at '{tx.merchant_id}' within {self._t.duplicate_window_minutes}m "
                                f"({', '.join(c_ids)})."
                            ),
                            evidence_refs=[f"sherlock://{data_source}/tx/{cid}" for cid in c_ids],
                            related_tx_ids=c_ids,
                        )
                    )

            # 4. Unusual timing (only when explicit timezone info is present)
            for tx in recent_txs:
                if not tx.has_explicit_tz or tx.local_hour is None:
                    continue
                if (
                    self._t.unusual_hour_start_local
                    <= tx.local_hour
                    < self._t.unusual_hour_end_local
                ):
                    signals.append(
                        DetectedSignal(
                            indicator_id=f"time-{tx.tx_id}",
                            indicator_type="unusual_timing",
                            severity="low",
                            description=(
                                f"Transaction {tx.tx_id} occurred during off-hours "
                                f"({tx.local_hour:02d}:00 local offset time)."
                            ),
                            evidence_refs=[f"sherlock://{data_source}/tx/{tx.tx_id}"],
                            related_tx_ids=[tx.tx_id],
                        )
                    )

        # 5. Existing fraud alerts correlation (supports actual public.fraud_alerts & fixtures)
        for idx, alert in enumerate(alerts):
            alert_id = str(alert.get("alert_id") or f"alert-{idx}")
            ind_type = str(
                alert.get("fraud_type")
                or alert.get("rule_triggered")
                or alert.get("indicator_type")
                or "alert_signal"
            )
            sev_raw = str(alert.get("severity") or "").lower()
            if sev_raw not in {"low", "medium", "high"}:
                loss_val = alert.get("loss_amount_inr")
                try:
                    sev_raw = (
                        "high" if loss_val is not None and float(loss_val) >= 50000 else "medium"
                    )
                except (TypeError, ValueError):
                    sev_raw = "medium"
            sev = sev_raw
            tx_ref = alert.get("transaction_id")
            alert_status = alert.get("alert_status") or alert.get("status") or "open"
            related = [str(tx_ref)] if tx_ref else []
            signals.append(
                DetectedSignal(
                    indicator_id=f"alert-{alert_id}",
                    indicator_type=f"alert:{ind_type}",
                    severity=sev,
                    description=(
                        f"Existing fraud alert '{alert_id}' ({ind_type}, "
                        f"status={alert_status}, severity={sev}) "
                        "requires investigative verification (not proof of fraud)."
                    ),
                    evidence_refs=[f"sherlock://{data_source}/alert/{alert_id}"],
                    related_tx_ids=related,
                )
            )

        return signals, limitations
