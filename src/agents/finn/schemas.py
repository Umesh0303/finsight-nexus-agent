"""Pydantic v2 schemas for FINN Financial Intelligence Agent."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FinancialIntent(StrEnum):
    """Supported financial intelligence intents."""

    ACCOUNT_BALANCES = "account_balances"
    TRANSACTION_SUMMARY = "transaction_summary"
    SPENDING_ANALYSIS = "spending_analysis"
    CATEGORY_BREAKDOWN = "category_breakdown"
    FINANCIAL_TRENDS = "financial_trends"
    PERIOD_COMPARISON = "period_comparison"
    CASH_FLOW_KPI = "cash_flow_kpi"
    COMPREHENSIVE_REVIEW = "comprehensive_review"


class TransactionDirection(StrEnum):
    """Transaction cashflow direction."""

    DEBIT = "debit"
    CREDIT = "credit"


class TransactionStatus(StrEnum):
    """Settlement lifecycle status of a transaction."""

    SETTLED = "settled"
    PENDING = "pending"
    FAILED = "failed"
    REVERSED = "reversed"


class AnalysisPeriod(BaseModel):
    """Explicit time window used for financial calculations."""

    model_config = ConfigDict(frozen=True)

    start: datetime
    end: datetime
    label: str
    duration_days: int | None = Field(default=None, ge=1)


class AccountSummary(BaseModel):
    """Validated account intelligence summary."""

    model_config = ConfigDict(frozen=True)

    account_count: int
    total_balance_by_currency: dict[str, str]
    balances_by_type: dict[str, str]
    statuses: dict[str, int]
    invalid_records_skipped: int = 0


class FinancialMetric(BaseModel):
    """Deterministic financial KPI with exact Decimal string value and provenance."""

    model_config = ConfigDict(frozen=True)

    name: str
    value: str
    unit: str
    period: str
    calculation_context: str


class FinancialFinding(BaseModel):
    """Structured financial finding backed by an evidence reference."""

    model_config = ConfigDict(frozen=True)

    title: str
    summary: str
    evidence_ref: str


class FinnAnalysisResponse(BaseModel):
    """Complete structured output produced by FINN."""

    model_config = ConfigDict(frozen=True)

    agent_name: Literal["finn"] = "finn"
    status: Literal["success", "failed"]
    intent: FinancialIntent
    customer_scope: str
    period: AnalysisPeriod
    currency: str
    customer_id: str | None = None
    account_summary: AccountSummary | None = None
    total_balance: dict[str, str] = Field(default_factory=dict)
    income_summary: dict[str, str] = Field(default_factory=dict)
    expense_summary: dict[str, str] = Field(default_factory=dict)
    spending_categories: list[dict[str, str]] = Field(default_factory=list)
    cash_flow: dict[str, str] = Field(default_factory=dict)
    trends: list[dict[str, Any]] = Field(default_factory=list)
    recurring_payments: list[dict[str, Any]] = Field(default_factory=list)
    insights: list[str] = Field(default_factory=list)
    reporting_period: AnalysisPeriod | None = None
    findings: list[FinancialFinding] = Field(default_factory=list)
    metrics: list[FinancialMetric] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    data_source: str = "synthetic_fixture"
    is_mock: bool = True
    execution_metadata: dict[str, Any] = Field(default_factory=dict)


class NormalizedTransaction(BaseModel):
    """Validated transaction record for deterministic Decimal analysis."""

    model_config = ConfigDict(frozen=True)

    transaction_id: str | None = None
    customer_id: str | UUID | None = None
    merchant_name: str = "unknown"
    category: str = "uncategorized"
    amount: Decimal
    currency: str
    direction: TransactionDirection
    status: TransactionStatus
    occurred_at: datetime
    is_recurring: bool = False
