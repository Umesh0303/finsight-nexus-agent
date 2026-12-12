"""Tests for SHERLOCK deterministic anomaly detectors and risk scoring."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from src.agents.sherlock.detectors import AnomalyDetector, DetectorThresholds
from src.agents.sherlock.risk_scorer import RiskScorer, RiskScoringConfig
from src.agents.sherlock.schemas import RiskTier


def test_detector_identifies_unusual_amount_new_merchant_and_off_hours() -> None:
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=30)
    detector = AnomalyDetector()

    txs, currency, norm_limits = detector.normalize_transactions(
        [
            {
                "transaction_id": "b1",
                "merchant_id": "grocer",
                "amount": "-100.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=40)).isoformat(),
            },
            {
                "transaction_id": "b2",
                "merchant_id": "grocer",
                "amount": "-100.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=35)).isoformat(),
            },
            {
                "transaction_id": "a1",
                "merchant_id": "unknown_intl",
                "amount": "-900.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=1)).replace(hour=3, minute=0).isoformat(),
            },
        ]
    )
    assert currency == "USD"
    assert norm_limits == []

    signals, det_limits = detector.detect(
        transactions=txs, alerts=[], baseline_cutoff=cutoff, data_source="test"
    )
    assert det_limits == []
    types = {s.indicator_type for s in signals}
    assert {"unusual_amount", "new_or_unusual_merchant", "unusual_timing"}.issubset(types)
    for sig in signals:
        assert len(sig.evidence_refs) >= 1


def test_detector_velocity_and_duplicate_and_timezone_normalization() -> None:
    now = datetime(2026, 12, 12, 14, 0, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=30)
    detector = AnomalyDetector(
        thresholds=DetectorThresholds(velocity_window_minutes=60, velocity_max_count=2)
    )

    # 3 transactions within 15 minutes, two of them identical merchant/amount within 5m
    # Includes non-UTC timezone (+05:30)
    txs, currency, _ = detector.normalize_transactions(
        [
            {
                "transaction_id": "v1",
                "merchant_id": "cafe",
                "amount": "-15.00",
                "currency": "USD",
                "timestamp": "2026-12-12T15:30:00+05:30",  # 10:00 UTC
            },
            {
                "transaction_id": "v2",
                "merchant_id": "cafe",
                "amount": "-15.00",
                "currency": "USD",
                "timestamp": "2026-12-12T10:03:00Z",
            },
            {
                "transaction_id": "v3",
                "merchant_id": "bookshop",
                "amount": "-22.00",
                "currency": "USD",
                "timestamp": "2026-12-12T10:12:00Z",
            },
        ]
    )
    assert currency == "USD"
    signals, _ = detector.detect(
        transactions=txs, alerts=[], baseline_cutoff=cutoff, data_source="test"
    )
    types = {s.indicator_type for s in signals}
    assert "high_velocity" in types
    assert "potential_duplicate" in types


def test_detector_handles_missing_invalid_and_mixed_currencies() -> None:
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    detector = AnomalyDetector()
    txs, currency, limits = detector.normalize_transactions(
        [
            {
                "transaction_id": "usd1",
                "merchant_id": "m1",
                "amount": "-50.00",
                "currency": "USD",
                "timestamp": now.isoformat(),
            },
            {
                "transaction_id": "eur1",
                "merchant_id": "m2",
                "amount": "-80.00",
                "currency": "EUR",
                "timestamp": now.isoformat(),
            },
            {
                "transaction_id": "bad1",
                "merchant_id": "m3",
                "amount": "NaN",
                "currency": "USD",
                "timestamp": now.isoformat(),
            },
        ]
    )
    assert currency == "USD"
    assert len(txs) == 1
    assert any("Excluded 1 transaction(s)" in lim for lim in limits)
    assert any("Multiple currencies detected" in lim for lim in limits)


def test_false_positive_normal_transactions_produce_low_risk() -> None:
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=30)
    detector = AnomalyDetector()
    scorer = RiskScorer()

    txs, _, _ = detector.normalize_transactions(
        [
            {
                "transaction_id": "b1",
                "merchant_id": "grocer",
                "amount": "-80.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=40)).replace(hour=14).isoformat(),
            },
            {
                "transaction_id": "r1",
                "merchant_id": "grocer",
                "amount": "-85.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=2)).replace(hour=15).isoformat(),
            },
        ]
    )
    signals, _ = detector.detect(
        transactions=txs, alerts=[], baseline_cutoff=cutoff, data_source="test"
    )
    assert signals == []
    indicators, assessment = scorer.score(signals)
    assert indicators == []
    assert assessment.risk_score == Decimal("0.00")
    assert assessment.risk_tier == RiskTier.LOW
    assert "not constitute proof of fraud" in assessment.disclaimer


def test_risk_scorer_weights_correlation_bonus_and_cap() -> None:
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=30)
    detector = AnomalyDetector()
    scorer = RiskScorer(
        config=RiskScoringConfig(
            weights_by_type={
                "unusual_amount": Decimal("45.00"),
                "new_or_unusual_merchant": Decimal("35.00"),
                "unusual_timing": Decimal("30.00"),
            },
            correlation_bonus=Decimal("15.00"),
        )
    )
    txs, _, _ = detector.normalize_transactions(
        [
            {
                "transaction_id": "b1",
                "merchant_id": "grocer",
                "amount": "-50.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=40)).isoformat(),
            },
            {
                "transaction_id": "a1",
                "merchant_id": "new_shop",
                "amount": "-800.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=1)).replace(hour=2).isoformat(),
            },
        ]
    )
    signals, _ = detector.detect(
        transactions=txs, alerts=[], baseline_cutoff=cutoff, data_source="test"
    )
    _, assessment = scorer.score(signals)
    assert assessment.multi_indicator_correlation is True
    # 45 + 35 + 30 + 15 = 125 -> capped at 100.00
    assert assessment.risk_score == Decimal("100.00")
    assert assessment.risk_tier == RiskTier.HIGH
