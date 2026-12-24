"""Pydantic v2 schemas for ATLAS Business Intelligence & Analytics Agent."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class BusinessIntent(StrEnum):
    """Supported business intelligence and analytics intents."""

    MERCHANT_PERFORMANCE = "merchant_performance"
    REVENUE_ANALYSIS = "revenue_analysis"
    TRANSACTION_VOLUME = "transaction_volume"
    MERCHANT_COMPARISON = "merchant_comparison"
    CUSTOMER_SEGMENTATION = "customer_segmentation"
    BUSINESS_TRENDS = "business_trends"
    TRANSACTION_SUCCESS_RATE = "transaction_success_rate"
    SETTLEMENT_ANALYSIS = "settlement_analysis"
    INTERACTIVE_DASHBOARD = "interactive_dashboard"
    RISK_INDICATORS = "risk_indicators"
    GENERAL_BUSINESS_QUERY = "general_business_query"


class MerchantPerformance(BaseModel):
    """Deterministic merchant performance & settlement summary."""

    model_config = ConfigDict(frozen=True)

    merchant_id: str
    merchant_name: str
    category: str = "uncategorized"
    currency: str = "USD"
    transaction_count: int = 0
    settled_count: int | None = None
    pending_count: int | None = None
    failed_count: int | None = None
    reversed_count: int | None = None
    gross_volume: Decimal = Decimal("0.00")
    settled_revenue: Decimal | None = None
    success_rate_pct: Decimal | None = None


class BusinessMetric(BaseModel):
    """Deterministic business KPI with unit, period, and calculation context."""

    model_config = ConfigDict(frozen=True)

    name: str
    value: str
    unit: str
    period: str
    calculation_context: str


class BusinessFinding(BaseModel):
    """Structured business finding backed by an evidence reference."""

    model_config = ConfigDict(frozen=True)

    title: str
    summary: str
    evidence_ref: str


class CustomerSegment(BaseModel):
    """Aggregated customer behavioral segment summary."""

    model_config = ConfigDict(frozen=True)

    segment_name: str
    customer_count: int
    avg_spend: Decimal
    currency: str = "USD"


class PeriodComparison(BaseModel):
    """Period-over-period revenue comparison."""

    model_config = ConfigDict(frozen=True)

    current_period_label: str
    previous_period_label: str
    current_revenue: Decimal
    previous_revenue: Decimal
    change_pct: Decimal | None = None
    currency: str = "USD"


class DashboardFilterSpec(BaseModel):
    """Interactive filter definition for ATLAS business dashboards."""

    model_config = ConfigDict(frozen=True)

    filter_id: str
    label: str
    filter_type: Literal["date_range", "select", "multi_select"]
    options: list[dict[str, str]] = Field(default_factory=list)
    selected_values: list[str] = Field(default_factory=list)


class DashboardKPI(BaseModel):
    """Structured KPI card definition for ATLAS dashboards."""

    model_config = ConfigDict(frozen=True)

    kpi_id: str
    label: str
    value: str
    unit: str
    period: str
    trend_direction: Literal["up", "down", "neutral"] = "neutral"
    change_pct: str | None = None
    drill_down_ref: str | None = None


class DashboardChart(BaseModel):
    """Interactive chart contract rendered by the FinSight frontend."""

    model_config = ConfigDict(frozen=True)

    chart_id: str
    chart_type: Literal["bar", "line", "pie", "donut"]
    title: str
    x_axis: str
    y_axis: str
    series: list[dict[str, Any]] = Field(default_factory=list)
    data: list[dict[str, Any]] = Field(default_factory=list)
    applicable_filters: list[str] = Field(default_factory=list)
    cross_filter_key: str | None = None
    drill_down_enabled: bool = True


class DashboardTable(BaseModel):
    """Interactive data table contract with drill-down support."""

    model_config = ConfigDict(frozen=True)

    table_id: str
    title: str
    columns: list[dict[str, str]] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    applicable_filters: list[str] = Field(default_factory=list)
    drill_down_key: str | None = None


class AtlasDashboardContract(BaseModel):
    """Complete interactive dashboard contract produced by ATLAS."""

    model_config = ConfigDict(frozen=True)

    dashboard_id: str
    title: str
    description: str
    generated_at: datetime
    data_source: str
    filters: list[DashboardFilterSpec] = Field(default_factory=list)
    kpis: list[DashboardKPI] = Field(default_factory=list)
    charts: list[DashboardChart] = Field(default_factory=list)
    tables: list[DashboardTable] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AtlasAnalysisResponse(BaseModel):
    """Complete structured output produced by ATLAS."""

    model_config = ConfigDict(frozen=True)

    agent_name: Literal["atlas"] = "atlas"
    status: Literal["success", "failed"]
    intent: BusinessIntent
    customer_scope: str
    period_label: str
    currency: str
    merchant_rankings: list[MerchantPerformance] = Field(default_factory=list)
    customer_segments: list[CustomerSegment] = Field(default_factory=list)
    period_comparison: PeriodComparison | None = None
    findings: list[BusinessFinding] = Field(default_factory=list)
    metrics: list[BusinessMetric] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    data_source: str = "synthetic_fixture"
    is_mock: bool = True
    execution_metadata: dict[str, Any] = Field(default_factory=dict)
    dashboard: AtlasDashboardContract | None = None
