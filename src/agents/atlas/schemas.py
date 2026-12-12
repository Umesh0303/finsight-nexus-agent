"""Pydantic v2 schemas for ATLAS Business Intelligence & Analytics Agent."""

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
