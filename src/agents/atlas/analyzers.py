"""Deterministic Decimal business intelligence analyzers for ATLAS."""

from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import uuid4

from src.agents.atlas.schemas import (
    AtlasDashboardContract,
    BusinessMetric,
    CustomerSegment,
    DashboardChart,
    DashboardFilterSpec,
    DashboardKPI,
    DashboardTable,
    MerchantPerformance,
    PeriodComparison,
)
from src.agents.finn.analyzers import parse_datetime_utc, parse_decimal_safe

_Q2 = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_Q2, rounding=ROUND_HALF_UP)


class AtlasBusinessAnalyzer:
    """Computes merchant, revenue, settlement, segment, and period KPIs in Decimal."""

    def analyze_merchant_transactions(
        self,
        raw_transactions: list[dict[str, Any]],
        *,
        current_start: datetime,
        current_end: datetime,
        previous_start: datetime,
        period_label: str = "last_30_days",
    ) -> tuple[
        list[MerchantPerformance],
        list[BusinessMetric],
        PeriodComparison | None,
        str,
        list[str],
    ]:
        """Analyze granular merchant transactions scoped strictly to current vs. prior periods."""
        limitations: list[str] = []
        seen_ids: set[str] = set()
        valid_rows: list[tuple[str, str, str, Decimal, str, str, datetime]] = []
        duplicates = 0
        invalid = 0

        for row in raw_transactions:
            raw_id = row.get("transaction_id")
            tx_id = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else ""
            if tx_id:
                if tx_id in seen_ids:
                    duplicates += 1
                    continue
                seen_ids.add(tx_id)

            amt = parse_decimal_safe(row.get("amount"))
            currency_raw = row.get("currency")
            currency = str(currency_raw).strip().upper() if currency_raw else ""
            occurred_at = parse_datetime_utc(row.get("timestamp") or row.get("occurred_at"))
            status = str(row.get("status") or "settled").strip().lower()

            if (
                amt is None
                or not currency
                or len(currency) != 3
                or occurred_at is None
                or status not in {"settled", "pending", "failed", "reversed"}
            ):
                invalid += 1
                continue

            merchant_id = str(row.get("merchant_id") or "unknown").strip()
            merchant_name = str(row.get("merchant_name") or merchant_id).strip()
            category = str(row.get("category") or "uncategorized").strip().lower()
            valid_rows.append(
                (merchant_id, merchant_name, category, abs(amt), currency, status, occurred_at)
            )

        if duplicates > 0:
            limitations.append(f"Deduplicated {duplicates} duplicate transaction_id record(s).")
        if invalid > 0:
            limitations.append(
                f"Excluded {invalid} transaction(s) with invalid amount, currency, "
                "status, or timestamp."
            )

        if not valid_rows:
            limitations.append("No valid merchant transaction records were available.")
            return [], [], None, "UNKNOWN", limitations

        # Currency isolation (never combine currencies without FX source)
        cur_counts: dict[str, int] = defaultdict(int)
        for row_item in valid_rows:
            cur_counts[row_item[4]] += 1
        currencies = sorted(cur_counts.keys())
        primary_currency = max(currencies, key=lambda c: (cur_counts[c], c))
        if len(currencies) > 1:
            others = [c for c in currencies if c != primary_currency]
            limitations.append(
                f"Multiple currencies detected ({', '.join(currencies)}); "
                f"analyzed '{primary_currency}' only and excluded {', '.join(others)} without FX."
            )
        scoped_rows = [r for r in valid_rows if r[4] == primary_currency]

        # Separate current [current_start, current_end] vs prior [previous_start, current_start)
        by_merchant: dict[str, dict[str, Any]] = {}
        curr_revenue = Decimal("0.00")
        prev_revenue = Decimal("0.00")
        has_prev_records = False

        for m_id, m_name, cat, amt, _cur, status, ts in scoped_rows:
            if current_start <= ts <= current_end:
                bucket = by_merchant.setdefault(
                    m_id,
                    {
                        "merchant_name": m_name,
                        "category": cat,
                        "tx_count": 0,
                        "settled": 0,
                        "pending": 0,
                        "failed": 0,
                        "reversed": 0,
                        "gross_volume": Decimal("0.00"),
                        "settled_revenue": Decimal("0.00"),
                    },
                )
                bucket["tx_count"] += 1
                bucket["gross_volume"] += amt
                bucket[status] += 1
                if status == "settled":
                    bucket["settled_revenue"] += amt
                    curr_revenue += amt
            elif previous_start <= ts < current_start:
                has_prev_records = True
                if status == "settled":
                    prev_revenue += amt

        rankings: list[MerchantPerformance] = []
        total_tx = 0
        total_settled = 0
        total_failed = 0
        total_gross = Decimal("0.00")
        total_revenue = Decimal("0.00")

        for m_id, data in by_merchant.items():
            tx_c = int(data["tx_count"])
            s_c = int(data["settled"])
            f_c = int(data["failed"])
            success_rate = (
                _q2((Decimal(s_c) / Decimal(tx_c)) * Decimal("100")) if tx_c > 0 else None
            )
            gross = _q2(data["gross_volume"])
            rev = _q2(data["settled_revenue"])
            rankings.append(
                MerchantPerformance(
                    merchant_id=m_id,
                    merchant_name=str(data["merchant_name"]),
                    category=str(data["category"]),
                    currency=primary_currency,
                    transaction_count=tx_c,
                    settled_count=s_c,
                    pending_count=int(data["pending"]),
                    failed_count=f_c,
                    reversed_count=int(data["reversed"]),
                    gross_volume=gross,
                    settled_revenue=rev,
                    success_rate_pct=success_rate,
                )
            )
            total_tx += tx_c
            total_settled += s_c
            total_failed += f_c
            total_gross += gross
            total_revenue += rev

        rankings.sort(
            key=lambda m: (
                m.settled_revenue if m.settled_revenue is not None else m.gross_volume,
                m.gross_volume,
                m.merchant_id,
            ),
            reverse=True,
        )

        overall_success_rate = (
            _q2((Decimal(total_settled) / Decimal(total_tx)) * Decimal("100"))
            if total_tx > 0
            else Decimal("0.00")
        )
        overall_failure_rate = (
            _q2((Decimal(total_failed) / Decimal(total_tx)) * Decimal("100"))
            if total_tx > 0
            else Decimal("0.00")
        )

        metrics = [
            BusinessMetric(
                name="total_settled_revenue",
                value=str(_q2(total_revenue)),
                unit=primary_currency,
                period=period_label,
                calculation_context="Sum of current-period settled transaction amounts",
            ),
            BusinessMetric(
                name="total_gross_volume",
                value=str(_q2(total_gross)),
                unit=primary_currency,
                period=period_label,
                calculation_context=(
                    "Sum of current-period valid transaction amounts "
                    "(settled+pending+failed+reversed)"
                ),
            ),
            BusinessMetric(
                name="total_transaction_count",
                value=str(total_tx),
                unit="count",
                period=period_label,
                calculation_context="Deduplicated current-period valid transaction count",
            ),
            BusinessMetric(
                name="transaction_success_rate_pct",
                value=str(overall_success_rate),
                unit="percent",
                period=period_label,
                calculation_context=(
                    "(current_settled_count / current_total_transaction_count) * 100"
                ),
            ),
            BusinessMetric(
                name="transaction_failure_rate_pct",
                value=str(overall_failure_rate),
                unit="percent",
                period=period_label,
                calculation_context=(
                    "(current_failed_count / current_total_transaction_count) * 100"
                ),
            ),
        ]

        if not has_prev_records or prev_revenue == Decimal("0.00"):
            limitations.append(
                "Previous-period settled revenue is zero or unavailable; "
                "period-over-period revenue % change cannot be computed."
            )
            period_comp = PeriodComparison(
                current_period_label=period_label,
                previous_period_label=f"prior_{period_label}",
                current_revenue=_q2(curr_revenue),
                previous_revenue=_q2(prev_revenue),
                change_pct=None,
                currency=primary_currency,
            )
        else:
            change_pct = _q2(((curr_revenue - prev_revenue) / prev_revenue) * Decimal("100"))
            period_comp = PeriodComparison(
                current_period_label=period_label,
                previous_period_label=f"prior_{period_label}",
                current_revenue=_q2(curr_revenue),
                previous_revenue=_q2(prev_revenue),
                change_pct=change_pct,
                currency=primary_currency,
            )
            metrics.append(
                BusinessMetric(
                    name="period_over_period_revenue_change_pct",
                    value=str(change_pct),
                    unit="percent",
                    period=period_label,
                    calculation_context=(
                        "((current_revenue - previous_revenue) / previous_revenue) * 100"
                    ),
                )
            )

        return rankings, metrics, period_comp, primary_currency, limitations

    def analyze_merchant_rollups(
        self,
        raw_merchants: list[dict[str, Any]],
        *,
        currency: str = "USD",
        period_label: str = "current_period",
    ) -> tuple[list[MerchantPerformance], list[BusinessMetric], list[str]]:
        """Analyze aggregate merchant rows without fabricating settlement/success metrics."""
        rankings: list[MerchantPerformance] = []
        limitations: list[str] = []
        seen_merchants: dict[str, tuple[Decimal, int, str]] = {}
        exact_dups = 0
        conflicting_dups: list[str] = []
        skipped = 0
        missing_status_breakdown = False
        total_vol = Decimal("0.00")
        total_tx = 0

        for row in raw_merchants:
            vol = parse_decimal_safe(row.get("total_volume"))
            raw_count = row.get("tx_count")
            try:
                tx_c = int(raw_count) if raw_count is not None else -1
            except (TypeError, ValueError):
                tx_c = -1

            if vol is None or vol < Decimal("0") or tx_c < 0:
                skipped += 1
                continue

            m_id = str(row.get("merchant_id") or "unknown").strip()
            m_name = str(row.get("merchant_name") or m_id).strip()
            cat = str(row.get("category") or "uncategorized").strip().lower()
            vol_q = _q2(vol)

            # Duplicate & conflict handling for merchant_id rollups
            prev = seen_merchants.get(m_id)
            if prev is not None:
                if prev == (vol_q, tx_c, cat):
                    exact_dups += 1
                else:
                    conflicting_dups.append(m_id)
                continue
            seen_merchants[m_id] = (vol_q, tx_c, cat)

            # Only populate settled/success metrics when explicit breakdown exists in source
            raw_settled = row.get("settled_count")
            raw_settled_rev = parse_decimal_safe(row.get("settled_revenue"))
            if raw_settled is not None and raw_settled_rev is not None:
                try:
                    settled_c: int | None = int(raw_settled)
                except (TypeError, ValueError):
                    settled_c = None
                if (
                    settled_c is not None
                    and 0 <= settled_c <= tx_c
                    and raw_settled_rev >= Decimal("0")
                ):
                    settled_rev: Decimal | None = _q2(raw_settled_rev)
                    success_rate: Decimal | None = (
                        _q2((Decimal(settled_c) / Decimal(tx_c)) * Decimal("100"))
                        if tx_c > 0
                        else None
                    )
                else:
                    settled_c = None
                    settled_rev = None
                    success_rate = None
                    missing_status_breakdown = True
            else:
                settled_c = None
                settled_rev = None
                success_rate = None
                missing_status_breakdown = True

            rankings.append(
                MerchantPerformance(
                    merchant_id=m_id,
                    merchant_name=m_name,
                    category=cat,
                    currency=currency,
                    transaction_count=tx_c,
                    settled_count=settled_c,
                    gross_volume=vol_q,
                    settled_revenue=settled_rev,
                    success_rate_pct=success_rate,
                )
            )
            total_vol += vol_q
            total_tx += tx_c

        if skipped > 0:
            limitations.append(f"Skipped {skipped} invalid merchant rollup record(s).")
        if exact_dups > 0:
            limitations.append(f"Deduplicated {exact_dups} identical merchant rollup row(s).")
        if conflicting_dups:
            limitations.append(
                f"Excluded {len(conflicting_dups)} conflicting duplicate merchant rollup row(s) "
                f"({', '.join(conflicting_dups[:5])})."
            )
        if missing_status_breakdown and rankings:
            limitations.append(
                "Settlement and success-rate metrics (settled_count, settled_revenue, "
                "success_rate_pct) are unavailable from aggregate merchant rollups."
            )

        rankings.sort(
            key=lambda m: (m.gross_volume, m.transaction_count, m.merchant_id), reverse=True
        )

        metrics: list[BusinessMetric] = []
        if rankings:
            metrics = [
                BusinessMetric(
                    name="total_merchant_volume",
                    value=str(_q2(total_vol)),
                    unit=currency,
                    period=period_label,
                    calculation_context=(
                        "Sum of approved deduplicated merchant total_volume rollups"
                    ),
                ),
                BusinessMetric(
                    name="total_merchant_tx_count",
                    value=str(total_tx),
                    unit="count",
                    period=period_label,
                    calculation_context="Sum of approved deduplicated merchant tx_count rollups",
                ),
            ]
        return rankings, metrics, limitations

    def analyze_segments(
        self,
        raw_segments: list[dict[str, Any]],
        *,
        currency: str = "USD",
    ) -> tuple[list[CustomerSegment], list[str]]:
        """Analyze aggregate customer segments with duplicate and conflict protection."""
        segments: list[CustomerSegment] = []
        limitations: list[str] = []
        seen_segments: dict[str, tuple[int, Decimal]] = {}
        exact_dups = 0
        conflicting_dups: list[str] = []
        skipped = 0

        for row in raw_segments:
            avg_spend = parse_decimal_safe(row.get("avg_spend"))
            raw_count = row.get("customer_count")
            try:
                cust_count = int(raw_count) if raw_count is not None else -1
            except (TypeError, ValueError):
                cust_count = -1

            if avg_spend is None or avg_spend < Decimal("0") or cust_count < 0:
                skipped += 1
                continue

            seg_name = str(row.get("segment_name") or "unknown").strip()
            avg_q = _q2(avg_spend)
            key = seg_name.lower()
            prev = seen_segments.get(key)
            if prev is not None:
                if prev == (cust_count, avg_q):
                    exact_dups += 1
                else:
                    conflicting_dups.append(seg_name)
                continue
            seen_segments[key] = (cust_count, avg_q)

            segments.append(
                CustomerSegment(
                    segment_name=seg_name,
                    customer_count=cust_count,
                    avg_spend=avg_q,
                    currency=currency,
                )
            )

        if skipped > 0:
            limitations.append(f"Skipped {skipped} invalid customer segment record(s).")
        if exact_dups > 0:
            limitations.append(f"Deduplicated {exact_dups} identical customer segment row(s).")
        if conflicting_dups:
            limitations.append(
                f"Excluded {len(conflicting_dups)} conflicting duplicate customer segment row(s) "
                f"({', '.join(conflicting_dups[:5])})."
            )

        segments.sort(key=lambda s: (s.customer_count, s.avg_spend), reverse=True)
        return segments, limitations

    def build_dashboard(
        self,
        *,
        rankings: list[MerchantPerformance],
        segments: list[CustomerSegment],
        metrics: list[BusinessMetric],
        currency: str,
        period_label: str,
        data_source: str,
        is_mock: bool,
        title: str = "ATLAS Business Intelligence Dashboard",
        description: str = (
            "Interactive merchant performance, transaction volume, and customer "
            "segmentation dashboard generated from authorized aggregate records."
        ),
        filters: dict[str, Any] | None = None,
    ) -> AtlasDashboardContract:
        """Build a structured interactive dashboard contract from analyzed data."""
        active_filters = filters or {}
        merchant_filter = str(active_filters.get("merchant_id") or "").strip()
        category_filter = str(active_filters.get("category") or "").strip().lower()
        segment_filter = str(active_filters.get("segment_name") or "").strip().lower()
        date_range_filter = str(active_filters.get("date_range") or period_label).strip()

        filtered_rankings = [
            m
            for m in rankings
            if (not merchant_filter or m.merchant_id == merchant_filter)
            and (not category_filter or m.category.lower() == category_filter)
        ]
        filtered_segments = [
            s
            for s in segments
            if not segment_filter or s.segment_name.lower() == segment_filter
        ]

        total_volume = sum((m.gross_volume for m in filtered_rankings), Decimal("0.00"))
        total_tx = sum(m.transaction_count for m in filtered_rankings)
        total_seg_customers = sum(s.customer_count for s in filtered_segments)

        kpis: list[DashboardKPI] = [
            DashboardKPI(
                kpi_id="kpi-total-merchant-volume",
                label="Total Merchant Volume",
                value=str(_q2(total_volume)),
                unit=currency,
                period=date_range_filter,
                trend_direction="up" if total_volume > Decimal("0.00") else "neutral",
                drill_down_ref="table:merchant-rankings",
            ),
            DashboardKPI(
                kpi_id="kpi-total-transactions",
                label="Total Transactions",
                value=str(total_tx),
                unit="count",
                period=date_range_filter,
                trend_direction="up" if total_tx > 0 else "neutral",
                drill_down_ref="table:merchant-rankings",
            ),
            DashboardKPI(
                kpi_id="kpi-active-merchants",
                label="Analyzed Merchants",
                value=str(len(filtered_rankings)),
                unit="merchants",
                period=date_range_filter,
                trend_direction="neutral",
                drill_down_ref="table:merchant-rankings",
            ),
            DashboardKPI(
                kpi_id="kpi-segmented-customers",
                label="Segmented Customers",
                value=str(total_seg_customers),
                unit="customers",
                period=date_range_filter,
                trend_direction="neutral",
                drill_down_ref="table:customer-segments",
            ),
        ]

        filter_specs: list[DashboardFilterSpec] = [
            DashboardFilterSpec(
                filter_id="date_range",
                label="Date Range",
                filter_type="select",
                options=[
                    {"value": period_label, "label": period_label.replace("_", " ").title()},
                    {"value": "last_7_days", "label": "Last 7 Days"},
                    {"value": "last_30_days", "label": "Last 30 Days"},
                    {"value": "last_90_days", "label": "Last 90 Days"},
                ],
                selected_values=[date_range_filter],
            ),
            DashboardFilterSpec(
                filter_id="merchant_id",
                label="Merchant",
                filter_type="select",
                options=[
                    {"value": m.merchant_id, "label": m.merchant_name} for m in rankings
                ],
                selected_values=[merchant_filter] if merchant_filter else [],
            ),
            DashboardFilterSpec(
                filter_id="category",
                label="Category",
                filter_type="select",
                options=[
                    {"value": c, "label": c.title()}
                    for c in sorted({m.category for m in rankings})
                ],
                selected_values=[category_filter] if category_filter else [],
            ),
            DashboardFilterSpec(
                filter_id="segment_name",
                label="Customer Segment",
                filter_type="select",
                options=[
                    {
                        "value": s.segment_name,
                        "label": s.segment_name.replace("_", " ").title(),
                    }
                    for s in segments
                ],
                selected_values=[segment_filter] if segment_filter else [],
            ),
            DashboardFilterSpec(
                filter_id="status",
                label="Transaction Status",
                filter_type="select",
                options=[
                    {"value": "settled", "label": "Settled"},
                    {"value": "pending", "label": "Pending"},
                    {"value": "failed", "label": "Failed"},
                    {"value": "reversed", "label": "Reversed"},
                ],
                selected_values=(
                    [str(active_filters["status"])] if active_filters.get("status") else []
                ),
            ),
        ]

        category_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        for m in filtered_rankings:
            category_totals[m.category] += m.gross_volume

        charts: list[DashboardChart] = [
            DashboardChart(
                chart_id="merchant-volume-bar",
                chart_type="bar",
                title="Merchant Volume Ranking",
                x_axis="merchant_name",
                y_axis="gross_volume",
                series=[{"key": "gross_volume", "label": f"Volume ({currency})"}],
                data=[
                    {
                        "merchant_id": m.merchant_id,
                        "merchant_name": m.merchant_name,
                        "category": m.category,
                        "gross_volume": float(m.gross_volume),
                        "transaction_count": m.transaction_count,
                    }
                    for m in filtered_rankings
                ],
                applicable_filters=["date_range", "merchant_id", "category", "status"],
                cross_filter_key="merchant_id",
            ),
            DashboardChart(
                chart_id="merchant-tx-trend-line",
                chart_type="line",
                title="Transaction Count & Volume Distribution",
                x_axis="merchant_name",
                y_axis="transaction_count",
                series=[
                    {"key": "transaction_count", "label": "Transactions"},
                    {"key": "gross_volume", "label": f"Volume ({currency})"},
                ],
                data=[
                    {
                        "merchant_id": m.merchant_id,
                        "merchant_name": m.merchant_name,
                        "transaction_count": m.transaction_count,
                        "gross_volume": float(m.gross_volume),
                    }
                    for m in filtered_rankings
                ],
                applicable_filters=["date_range", "merchant_id", "category", "status"],
                cross_filter_key="merchant_id",
            ),
            DashboardChart(
                chart_id="category-share-donut",
                chart_type="donut",
                title="Volume Share by Merchant Category",
                x_axis="category",
                y_axis="gross_volume",
                series=[{"key": "gross_volume", "label": f"Share ({currency})"}],
                data=[
                    {"category": cat, "gross_volume": float(_q2(vol))}
                    for cat, vol in sorted(
                        category_totals.items(), key=lambda item: item[1], reverse=True
                    )
                ],
                applicable_filters=["date_range", "category"],
                cross_filter_key="category",
            ),
            DashboardChart(
                chart_id="segment-distribution-pie",
                chart_type="pie",
                title="Customer Segmentation Distribution",
                x_axis="segment_name",
                y_axis="customer_count",
                series=[{"key": "customer_count", "label": "Customers"}],
                data=[
                    {
                        "segment_name": s.segment_name,
                        "customer_count": s.customer_count,
                        "avg_spend": float(s.avg_spend),
                    }
                    for s in filtered_segments
                ],
                applicable_filters=["segment_name"],
                cross_filter_key="segment_name",
            ),
        ]

        tables: list[DashboardTable] = [
            DashboardTable(
                table_id="merchant-rankings",
                title="Merchant Performance Rankings",
                columns=[
                    {"key": "merchant_id", "label": "Merchant ID"},
                    {"key": "merchant_name", "label": "Merchant"},
                    {"key": "category", "label": "Category"},
                    {"key": "transaction_count", "label": "Transactions"},
                    {"key": "gross_volume", "label": f"Gross Volume ({currency})"},
                ],
                rows=[
                    {
                        "merchant_id": m.merchant_id,
                        "merchant_name": m.merchant_name,
                        "category": m.category,
                        "transaction_count": m.transaction_count,
                        "gross_volume": str(m.gross_volume),
                    }
                    for m in filtered_rankings
                ],
                applicable_filters=["date_range", "merchant_id", "category", "status"],
                drill_down_key="merchant_id",
            ),
            DashboardTable(
                table_id="customer-segments",
                title="Customer Behavioral Segments",
                columns=[
                    {"key": "segment_name", "label": "Segment"},
                    {"key": "customer_count", "label": "Customers"},
                    {"key": "avg_spend", "label": f"Avg Spend ({currency})"},
                ],
                rows=[
                    {
                        "segment_name": s.segment_name,
                        "customer_count": s.customer_count,
                        "avg_spend": str(s.avg_spend),
                    }
                    for s in filtered_segments
                ],
                applicable_filters=["segment_name"],
                drill_down_key="segment_name",
            ),
        ]

        return AtlasDashboardContract(
            dashboard_id=f"dash-{uuid4().hex[:12]}",
            title=title,
            description=description,
            generated_at=datetime.now(UTC),
            data_source=data_source,
            filters=filter_specs,
            kpis=kpis,
            charts=charts,
            tables=tables,
            metadata={
                "is_mock": is_mock,
                "currency": currency,
                "period_label": date_range_filter,
                "metric_count": len(metrics),
                "cross_filtering_enabled": True,
                "drill_down_enabled": True,
                "applied_filters": active_filters,
            },
        )
