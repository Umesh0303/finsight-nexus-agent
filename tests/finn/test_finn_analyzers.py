"""Deterministic Decimal unit tests for FINN account, transaction, spending, and KPI math."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from src.agents.finn.analyzers import (
    AccountAnalyzer,
    FinancialCalculator,
    TransactionNormalizer,
    parse_decimal_safe,
)
from src.agents.finn.schemas import AnalysisPeriod


def test_parse_decimal_safe_rejects_invalid_values() -> None:
    assert parse_decimal_safe("123.45") == Decimal("123.45")
    assert parse_decimal_safe(-50) == Decimal("-50")
    assert parse_decimal_safe(None) is None
    assert parse_decimal_safe(True) is None
    assert parse_decimal_safe("NaN") is None
    assert parse_decimal_safe("Infinity") is None
    assert parse_decimal_safe("not-a-number") is None


def test_account_analyzer_multiple_and_invalid_accounts() -> None:
    analyzer = AccountAnalyzer()
    summary, limits = analyzer.analyze(
        [
            {
                "account_type": "checking",
                "balance": "1000.25",
                "currency": "USD",
                "status": "active",
            },
            {
                "account_type": "savings",
                "balance": "2500.75",
                "currency": "USD",
                "status": "active",
            },
            {
                "account_type": "checking",
                "balance": "500.00",
                "currency": "EUR",
                "status": "frozen",
            },
            {"account_type": "checking", "balance": None, "currency": "USD", "status": "active"},
            {"account_type": "checking", "balance": "100.00", "currency": "", "status": "active"},
        ]
    )
    assert summary.account_count == 3
    assert summary.total_balance_by_currency == {"EUR": "500.00", "USD": "3501.00"}
    assert summary.balances_by_type["checking:USD"] == "1000.25"
    assert summary.statuses == {"active": 2, "frozen": 1}
    assert summary.invalid_records_skipped == 2
    assert len(limits) == 1


def test_transaction_normalizer_deduplicates_and_excludes_non_settled() -> None:
    normalizer = TransactionNormalizer()
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    settled, excluded, limits = normalizer.normalize(
        [
            {
                "transaction_id": "tx-1",
                "amount": "-100.00",
                "currency": "USD",
                "category": "groceries",
                "timestamp": now.isoformat(),
                "status": "settled",
            },
            # Duplicate tx-1
            {
                "transaction_id": "tx-1",
                "amount": "-100.00",
                "currency": "USD",
                "category": "groceries",
                "timestamp": now.isoformat(),
                "status": "settled",
            },
            # Non-settled (pending, failed, reversed)
            {
                "transaction_id": "tx-2",
                "amount": "-50.00",
                "currency": "USD",
                "category": "dining",
                "timestamp": now.isoformat(),
                "status": "pending",
            },
            {
                "transaction_id": "tx-3",
                "amount": "-75.00",
                "currency": "USD",
                "category": "dining",
                "timestamp": now.isoformat(),
                "status": "failed",
            },
            {
                "transaction_id": "tx-4",
                "amount": "-25.00",
                "currency": "USD",
                "category": "dining",
                "timestamp": now.isoformat(),
                "status": "reversed",
            },
            # Invalid amount
            {
                "transaction_id": "tx-5",
                "amount": "NaN",
                "currency": "USD",
                "category": "dining",
                "timestamp": now.isoformat(),
                "status": "settled",
            },
        ]
    )
    assert len(settled) == 1
    assert len(excluded) == 3
    assert any("Deduplicated 1" in lim for lim in limits)
    assert any("Excluded 1 transaction(s) with invalid" in lim for lim in limits)
    assert any("Excluded 3 non-settled" in lim for lim in limits)


def test_financial_kpis_exact_decimal_math_and_mixed_currencies() -> None:
    normalizer = TransactionNormalizer()
    calc = FinancialCalculator()
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    period = AnalysisPeriod(
        start=now - timedelta(days=10), end=now, label="last_10_days", duration_days=10
    )

    settled, _, _ = normalizer.normalize(
        [
            {
                "transaction_id": "c1",
                "amount": "1000.00",
                "currency": "USD",
                "category": "income",
                "timestamp": now.isoformat(),
                "status": "settled",
            },
            {
                "transaction_id": "d1",
                "amount": "-120.50",
                "currency": "USD",
                "category": "groceries",
                "timestamp": now.isoformat(),
                "status": "settled",
                "is_recurring": False,
            },
            {
                "transaction_id": "d2",
                "amount": "-79.50",
                "currency": "USD",
                "category": "utilities",
                "timestamp": now.isoformat(),
                "status": "settled",
                "is_recurring": True,
            },
            # Different currency (excluded safely)
            {
                "transaction_id": "eur1",
                "amount": "-50.00",
                "currency": "EUR",
                "category": "travel",
                "timestamp": now.isoformat(),
                "status": "settled",
            },
        ]
    )
    primary, filtered, cur_limits = calc.select_primary_currency(settled)
    assert primary == "USD"
    assert len(filtered) == 3
    assert any("Multiple currencies detected" in lim for lim in cur_limits)

    metrics, cats, _ = calc.compute_kpis(transactions=filtered, currency="USD", period=period)
    by_name = {m.name: m.value for m in metrics}
    # Independently verified exact Decimal expectations:
    # credits=1000.00, debits=200.00, net=800.00, count=3, avg=(1200/3)=400.00, daily=(200/10)=20.00
    assert by_name["total_credits"] == "1000.00"
    assert by_name["total_debits"] == "200.00"
    assert by_name["net_cash_flow"] == "800.00"
    assert by_name["transaction_count"] == "3"
    assert by_name["average_transaction_amount"] == "400.00"
    assert by_name["average_daily_spending"] == "20.00"
    assert by_name["largest_transaction_amount"] == "1000.00"
    assert by_name["smallest_transaction_amount"] == "79.50"
    assert by_name["recurring_spending"] == "79.50"
    assert cats == {"groceries": "120.50", "utilities": "79.50"}


def test_period_comparison_handles_zero_previous_and_empty_history() -> None:
    calc = FinancialCalculator()
    normalizer = TransactionNormalizer()
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    curr, _, _ = normalizer.normalize(
        [
            {
                "transaction_id": "1",
                "amount": "-300.00",
                "currency": "USD",
                "category": "groceries",
                "timestamp": now.isoformat(),
                "status": "settled",
            }
        ]
    )
    prev, _, _ = normalizer.normalize(
        [
            {
                "transaction_id": "2",
                "amount": "-200.00",
                "currency": "USD",
                "category": "groceries",
                "timestamp": (now - timedelta(days=35)).isoformat(),
                "status": "settled",
            }
        ]
    )

    metric, limits = calc.compute_period_comparison(
        current_txs=curr, previous_txs=prev, currency="USD", period_label="30d"
    )
    assert metric is not None
    assert metric.value == "50.00"
    assert limits == []

    # Zero previous period -> None + explicit limitation (no division by zero)
    metric_zero, limits_zero = calc.compute_period_comparison(
        current_txs=curr, previous_txs=[], currency="USD", period_label="30d"
    )
    assert metric_zero is None
    assert len(limits_zero) == 1
