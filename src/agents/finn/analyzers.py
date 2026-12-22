"""Deterministic Decimal financial analyzers for FINN (zero floating-point math)."""

from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from src.agents.finn.schemas import (
    AccountSummary,
    AnalysisPeriod,
    FinancialMetric,
    NormalizedTransaction,
    TransactionDirection,
    TransactionStatus,
)

_QUANT_2 = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_QUANT_2, rounding=ROUND_HALF_UP)


def parse_decimal_safe(raw: Any) -> Decimal | None:
    """Parse monetary value safely into finite Decimal; return None if invalid."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        dec = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    if not dec.is_finite():
        return None
    return dec


def parse_datetime_utc(raw: Any) -> datetime | None:
    """Parse ISO-8601 timestamp or datetime into timezone-aware UTC datetime."""
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


class AccountAnalyzer:
    """Analyzes authorized account records using Decimal arithmetic."""

    def analyze(self, raw_accounts: list[dict[str, Any]]) -> tuple[AccountSummary, list[str]]:
        """Summarize balances by currency/type and record missing/invalid account data."""
        totals_by_currency: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        balances_by_type: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        statuses: dict[str, int] = defaultdict(int)
        limitations: list[str] = []
        valid_count = 0
        skipped = 0

        for row in raw_accounts:
            currency_raw = row.get("currency")
            currency = str(currency_raw).strip().upper() if currency_raw else ""
            if not currency or len(currency) != 3:
                skipped += 1
                continue

            if "balance" in row:
                balance = parse_decimal_safe(row.get("balance"))
                if balance is None:
                    skipped += 1
                    continue
                totals_by_currency[currency] += balance
                acc_type = str(row.get("account_type") or "unknown").strip().lower()
                balances_by_type[f"{acc_type}:{currency}"] += balance

            valid_count += 1
            acc_status = str(row.get("status") or "unknown").strip().lower()
            statuses[acc_status] += 1

        if skipped > 0:
            limitations.append(
                f"Skipped {skipped} account record(s) due to missing/invalid currency or balance."
            )
        if valid_count > 0 and not totals_by_currency:
            limitations.append(
                "Account balance values are not stored on public.accounts; "
                "reporting account metadata only without inventing balances."
            )
        if valid_count == 0 and raw_accounts:
            limitations.append("No valid account records remained after validation.")

        summary = AccountSummary(
            account_count=valid_count,
            total_balance_by_currency={
                cur: str(_q2(val)) for cur, val in sorted(totals_by_currency.items())
            },
            balances_by_type={key: str(_q2(val)) for key, val in sorted(balances_by_type.items())},
            statuses=dict(sorted(statuses.items())),
            invalid_records_skipped=skipped,
        )
        return summary, limitations


class TransactionNormalizer:
    """Validates, deduplicates, and separates settled vs. non-settled transactions."""

    def normalize(
        self, raw_transactions: list[dict[str, Any]]
    ) -> tuple[list[NormalizedTransaction], list[NormalizedTransaction], list[str]]:
        """Return (settled_txs, excluded_non_settled_txs, limitations)."""
        seen_ids: set[str] = set()
        settled: list[NormalizedTransaction] = []
        excluded: list[NormalizedTransaction] = []
        limitations: list[str] = []
        duplicates = 0
        invalid = 0
        direction_conflicts = 0
        conflicting_ids: list[str] = []

        for row in raw_transactions:
            tx_id_raw = row.get("transaction_id")
            tx_id = str(tx_id_raw).strip() if tx_id_raw is not None else None
            if tx_id:
                if tx_id in seen_ids:
                    duplicates += 1
                    continue
                seen_ids.add(tx_id)

            raw_amt = parse_decimal_safe(row.get("amount"))
            currency_raw = row.get("currency")
            currency = str(currency_raw).strip().upper() if currency_raw else ""
            occurred_at = parse_datetime_utc(row.get("timestamp") or row.get("occurred_at"))

            if raw_amt is None or not currency or len(currency) != 3 or occurred_at is None:
                invalid += 1
                continue

            # Explicit validation policy for amount sign vs. direction:
            # - credit + negative amount is contradictory and must be rejected.
            # - debit + negative amount is treated as signed debit (no double-negation).
            dir_raw = str(row.get("direction") or "").strip().lower()
            if dir_raw == "credit":
                if raw_amt < Decimal("0"):
                    direction_conflicts += 1
                    if tx_id:
                        conflicting_ids.append(tx_id)
                    continue
                direction = TransactionDirection.CREDIT
                abs_amount = raw_amt
            elif dir_raw == "debit":
                direction = TransactionDirection.DEBIT
                abs_amount = abs(raw_amt)
            elif dir_raw:
                invalid += 1
                continue
            elif raw_amt < Decimal("0"):
                direction = TransactionDirection.DEBIT
                abs_amount = abs(raw_amt)
            else:
                # Default positive amounts without direction: credit for income/refund, else debit
                cat_lower = str(row.get("category") or "").strip().lower()
                if cat_lower in {"income", "salary", "payroll", "deposit", "refund"}:
                    direction = TransactionDirection.CREDIT
                else:
                    direction = TransactionDirection.DEBIT
                abs_amount = raw_amt

            status_raw = str(row.get("status") or "settled").strip().lower()
            try:
                tx_status = TransactionStatus(status_raw)
            except ValueError:
                invalid += 1
                continue

            cust_raw = row.get("customer_id")
            cust_id: str | UUID | None = None
            if cust_raw is not None:
                raw_text = str(cust_raw).strip()
                if raw_text:
                    try:
                        cust_id = UUID(raw_text)
                    except ValueError:
                        cust_id = raw_text

            tx = NormalizedTransaction(
                transaction_id=tx_id,
                customer_id=cust_id,
                merchant_name=str(row.get("merchant_name") or row.get("merchant_id") or "unknown"),
                category=str(row.get("category") or "uncategorized").strip().lower(),
                amount=abs_amount,
                currency=currency,
                direction=direction,
                status=tx_status,
                occurred_at=occurred_at,
                is_recurring=bool(row.get("is_recurring", False)),
            )
            if tx_status == TransactionStatus.SETTLED:
                settled.append(tx)
            else:
                excluded.append(tx)

        if duplicates > 0:
            limitations.append(f"Deduplicated {duplicates} duplicate transaction_id record(s).")
        if direction_conflicts > 0:
            refs = f" ({', '.join(conflicting_ids[:5])})" if conflicting_ids else ""
            limitations.append(
                f"Excluded {direction_conflicts} transaction(s) with contradictory negative "
                f"amount and explicit 'credit' direction{refs}."
            )
        if invalid > 0:
            limitations.append(
                f"Excluded {invalid} transaction(s) with invalid amount, currency, "
                "status, or timestamp."
            )
        if excluded:
            limitations.append(
                f"Excluded {len(excluded)} non-settled transaction(s) "
                "(pending/failed/reversed) from settled KPIs."
            )

        return settled, excluded, limitations


class FinancialCalculator:
    """Computes transaction, spending, trend, and KPI metrics using Decimal."""

    def select_primary_currency(
        self, transactions: list[NormalizedTransaction]
    ) -> tuple[str | None, list[NormalizedTransaction], list[str]]:
        """Ensure single-currency calculation without unverified FX conversion."""
        if not transactions:
            return None, [], []
        counts: dict[str, int] = defaultdict(int)
        for tx in transactions:
            counts[tx.currency] += 1
        currencies = sorted(counts.keys())
        if len(currencies) == 1:
            return currencies[0], transactions, []

        primary = max(currencies, key=lambda c: (counts[c], c))
        filtered = [tx for tx in transactions if tx.currency == primary]
        others = [c for c in currencies if c != primary]
        return (
            primary,
            filtered,
            [
                f"Multiple currencies detected ({', '.join(currencies)}); "
                f"calculated KPIs for '{primary}' only and excluded {', '.join(others)} "
                f"because no FX conversion source is available."
            ],
        )

    def compute_kpis(
        self,
        *,
        transactions: list[NormalizedTransaction],
        currency: str,
        period: AnalysisPeriod,
    ) -> tuple[list[FinancialMetric], dict[str, str], dict[str, str]]:
        """Return (metrics, category_spending, merchant_spending)."""
        if not transactions:
            return [], {}, {}

        total_credits = Decimal("0.00")
        total_debits = Decimal("0.00")
        category_spend: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        merchant_spend: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        recurring_spend = Decimal("0.00")

        for tx in transactions:
            if tx.direction == TransactionDirection.CREDIT:
                total_credits += tx.amount
            else:
                total_debits += tx.amount
                category_spend[tx.category] += tx.amount
                merchant_spend[tx.merchant_name] += tx.amount
                if tx.is_recurring:
                    recurring_spend += tx.amount

        tx_count = len(transactions)
        total_volume = total_credits + total_debits
        net_cash_flow = total_credits - total_debits
        avg_tx = total_volume / Decimal(tx_count)

        if period.duration_days is not None:
            days = max(1, period.duration_days)
        else:
            elapsed_seconds = max(0.0, (period.end - period.start).total_seconds())
            days = max(1, round(elapsed_seconds / 86400))
        avg_daily_spend = total_debits / Decimal(days)

        largest_tx = max(transactions, key=lambda t: t.amount)
        smallest_tx = min(transactions, key=lambda t: t.amount)

        metrics = [
            FinancialMetric(
                name="total_credits",
                value=str(_q2(total_credits)),
                unit=currency,
                period=period.label,
                calculation_context="Sum of settled credit transactions",
            ),
            FinancialMetric(
                name="total_debits",
                value=str(_q2(total_debits)),
                unit=currency,
                period=period.label,
                calculation_context="Sum of settled debit transactions",
            ),
            FinancialMetric(
                name="net_cash_flow",
                value=str(_q2(net_cash_flow)),
                unit=currency,
                period=period.label,
                calculation_context="total_credits - total_debits (settled)",
            ),
            FinancialMetric(
                name="transaction_count",
                value=str(tx_count),
                unit="count",
                period=period.label,
                calculation_context="Count of deduplicated settled transactions",
            ),
            FinancialMetric(
                name="average_transaction_amount",
                value=str(_q2(avg_tx)),
                unit=currency,
                period=period.label,
                calculation_context="(total_credits + total_debits) / transaction_count",
            ),
            FinancialMetric(
                name="average_daily_spending",
                value=str(_q2(avg_daily_spend)),
                unit=currency,
                period=period.label,
                calculation_context=f"total_debits / {days} day(s)",
            ),
            FinancialMetric(
                name="largest_transaction_amount",
                value=str(_q2(largest_tx.amount)),
                unit=currency,
                period=period.label,
                calculation_context=f"Max settled transaction ({largest_tx.direction.value})",
            ),
            FinancialMetric(
                name="smallest_transaction_amount",
                value=str(_q2(smallest_tx.amount)),
                unit=currency,
                period=period.label,
                calculation_context=f"Min settled transaction ({smallest_tx.direction.value})",
            ),
            FinancialMetric(
                name="recurring_spending",
                value=str(_q2(recurring_spend)),
                unit=currency,
                period=period.label,
                calculation_context="Sum of settled recurring debit transactions",
            ),
        ]

        cat_out = {
            k: str(_q2(v))
            for k, v in sorted(category_spend.items(), key=lambda item: item[1], reverse=True)
        }
        merch_out = {
            k: str(_q2(v))
            for k, v in sorted(merchant_spend.items(), key=lambda item: item[1], reverse=True)
        }
        return metrics, cat_out, merch_out

    def compute_period_comparison(
        self,
        *,
        current_txs: list[NormalizedTransaction],
        previous_txs: list[NormalizedTransaction],
        currency: str,
        period_label: str,
    ) -> tuple[FinancialMetric | None, list[str]]:
        """Compute period-over-period debit spending % change safely."""
        curr_spend = sum(
            (t.amount for t in current_txs if t.direction == TransactionDirection.DEBIT),
            Decimal("0.00"),
        )
        prev_spend = sum(
            (t.amount for t in previous_txs if t.direction == TransactionDirection.DEBIT),
            Decimal("0.00"),
        )
        if not previous_txs or prev_spend == Decimal("0.00"):
            return (
                None,
                [
                    "Previous-period spending is zero or unavailable; "
                    "period-over-period percentage change cannot be computed."
                ],
            )
        pct_change = ((curr_spend - prev_spend) / prev_spend) * Decimal("100")
        metric = FinancialMetric(
            name="period_over_period_spending_change_pct",
            value=str(_q2(pct_change)),
            unit="percent",
            period=period_label,
            calculation_context=(
                f"((current={_q2(curr_spend)} - previous={_q2(prev_spend)}) / "
                f"previous={_q2(prev_spend)}) * 100 in {currency}"
            ),
        )
        return metric, []
