"""Tests for ATLAS Decimal business analyzers and BusinessIntentClassifier."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from src.agents.atlas.analyzers import AtlasBusinessAnalyzer
from src.agents.atlas.classifier import BusinessIntentClassifier
from src.agents.atlas.schemas import BusinessIntent


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Analyze merchant performance", BusinessIntent.MERCHANT_PERFORMANCE),
        ("Show total revenue analysis", BusinessIntent.REVENUE_ANALYSIS),
        ("What is our transaction volume?", BusinessIntent.TRANSACTION_VOLUME),
        ("Compare merchant rankings", BusinessIntent.MERCHANT_COMPARISON),
        ("Show customer segmentation breakdown", BusinessIntent.CUSTOMER_SEGMENTATION),
        ("Analyze business trends over time", BusinessIntent.BUSINESS_TRENDS),
        ("What is our transaction success rate?", BusinessIntent.TRANSACTION_SUCCESS_RATE),
        ("Analyze settlement payouts", BusinessIntent.SETTLEMENT_ANALYSIS),
    ],
)
async def test_business_intent_classifier_all_intents(query: str, expected: BusinessIntent) -> None:
    classifier = BusinessIntentClassifier()
    assert await classifier.classify(query) == expected


async def test_business_intent_classifier_llm_fallback() -> None:
    class _BrokenLLM:
        async def generate_structured(
            self, *, model: str, system_prompt: str, user_prompt: str, schema: type[Any]
        ) -> Any:
            _ = (model, system_prompt, user_prompt, schema)
            raise RuntimeError("Gemini offline")

    classifier = BusinessIntentClassifier(llm_client=_BrokenLLM())
    assert await classifier.classify("Give me an executive overview") == (
        BusinessIntent.GENERAL_BUSINESS_QUERY
    )


def test_atlas_granular_transactions_dedup_statuses_currencies_and_period() -> None:
    analyzer = AtlasBusinessAnalyzer()
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    current_start = now - timedelta(days=30)
    previous_start = current_start - timedelta(days=30)

    rankings, metrics, comp, currency, limits = analyzer.analyze_merchant_transactions(
        [
            # Current period settled for Merchant A
            {
                "transaction_id": "t1",
                "merchant_id": "mA",
                "merchant_name": "Merchant A",
                "category": "retail",
                "amount": "200.00",
                "currency": "USD",
                "status": "settled",
                "timestamp": (now - timedelta(days=5)).isoformat(),
            },
            # Duplicate t1 (must be deduplicated)
            {
                "transaction_id": "t1",
                "merchant_id": "mA",
                "merchant_name": "Merchant A",
                "category": "retail",
                "amount": "200.00",
                "currency": "USD",
                "status": "settled",
                "timestamp": (now - timedelta(days=5)).isoformat(),
            },
            # Failed transaction for Merchant A (counted in gross_volume, not settled_revenue)
            {
                "transaction_id": "t2",
                "merchant_id": "mA",
                "merchant_name": "Merchant A",
                "category": "retail",
                "amount": "50.00",
                "currency": "USD",
                "status": "failed",
                "timestamp": (now - timedelta(days=4)).isoformat(),
            },
            # Previous period settled for Merchant B (+05:30 timezone)
            {
                "transaction_id": "t3",
                "merchant_id": "mB",
                "merchant_name": "Merchant B",
                "category": "dining",
                "amount": "100.00",
                "currency": "USD",
                "status": "settled",
                "timestamp": (now - timedelta(days=35)).isoformat(),
            },
            # Mixed currency (EUR) -> excluded without FX
            {
                "transaction_id": "t4",
                "merchant_id": "mC",
                "amount": "999.00",
                "currency": "EUR",
                "status": "settled",
                "timestamp": now.isoformat(),
            },
        ],
        current_start=current_start,
        current_end=now,
        previous_start=previous_start,
        period_label="last_30_days",
    )

    assert currency == "USD"
    assert any("Deduplicated 1" in lim for lim in limits)
    assert any("Multiple currencies detected" in lim for lim in limits)
    assert rankings[0].merchant_id == "mA"
    assert rankings[0].settled_revenue == Decimal("200.00")
    assert rankings[0].gross_volume == Decimal("250.00")
    assert rankings[0].failed_count == 1

    by_name = {m.name: m.value for m in metrics}
    # Current-period KPIs only (t1=200.00 settled, t2=50.00 failed; t3=100.00 is in prior period)
    assert by_name["total_settled_revenue"] == "200.00"
    assert by_name["total_gross_volume"] == "250.00"
    assert by_name["total_transaction_count"] == "2"
    assert by_name["transaction_success_rate_pct"] == "50.00"
    assert by_name["transaction_failure_rate_pct"] == "50.00"
    assert comp is not None
    assert comp.current_revenue == Decimal("200.00")
    assert comp.previous_revenue == Decimal("100.00")
    assert comp.change_pct == Decimal("100.00")


def test_atlas_empty_and_incomplete_datasets() -> None:
    analyzer = AtlasBusinessAnalyzer()
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    rankings, metrics, comp, currency, limits = analyzer.analyze_merchant_transactions(
        [],
        current_start=now - timedelta(days=30),
        current_end=now,
        previous_start=now - timedelta(days=60),
    )
    assert rankings == []
    assert metrics == []
    assert comp is None
    assert currency == "UNKNOWN"
    assert len(limits) == 1

    rollups, r_metrics, r_limits = analyzer.analyze_merchant_rollups(
        [{"merchant_id": "bad", "total_volume": "NaN", "tx_count": -1}]
    )
    assert rollups == []
    assert r_metrics == []
    assert any("Skipped 1 invalid" in lim for lim in r_limits)

    segs, s_limits = analyzer.analyze_segments(
        [{"segment_name": "bad", "customer_count": -5, "avg_spend": "10.00"}]
    )
    assert segs == []
    assert any("Skipped 1 invalid" in lim for lim in s_limits)
