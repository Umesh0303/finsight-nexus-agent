"""Pydantic v2 schemas for SHERLOCK Fraud Detection & Investigation Agent."""

from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class FraudIntent(StrEnum):
    """Supported fraud detection and investigation intents."""

    ANOMALY_SCAN = "anomaly_scan"
    VELOCITY_ANALYSIS = "velocity_analysis"
    ALERT_INVESTIGATION = "alert_investigation"
    BASELINE_DEVIATION = "baseline_deviation"
    DUPLICATE_CHECK = "duplicate_check"
    COMPREHENSIVE_INVESTIGATION = "comprehensive_investigation"


class RiskTier(StrEnum):
    """Non-conclusive investigative risk tiers."""

    LOW = "low"
    MODERATE = "moderate"
    ELEVATED = "elevated"
    HIGH = "high"


class InvestigationRiskLevel(StrEnum):
    """Standardized evidence-based risk levels for SHERLOCK investigations."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class AnomalyIndicator(BaseModel):
    """Explainable anomaly or fraud indicator backed by traceable evidence."""

    model_config = ConfigDict(frozen=True)

    indicator_id: str
    indicator_type: str
    severity: Literal["low", "medium", "high"]
    weight: Decimal
    score_contribution: Decimal
    description: str
    evidence_refs: list[str] = Field(default_factory=list)


class RiskAssessment(BaseModel):
    """Deterministic, explainable risk score (never proof of fraud)."""

    model_config = ConfigDict(frozen=True)

    risk_score: Decimal = Field(..., ge=Decimal("0"), le=Decimal("100"))
    risk_tier: RiskTier
    indicator_count: int
    multi_indicator_correlation: bool = False
    score_breakdown: dict[str, str] = Field(default_factory=dict)
    disclaimer: str = (
        "Anomaly indicators and risk scores are investigative signals only "
        "and do not constitute proof of fraud."
    )


class SherlockInvestigationResponse(BaseModel):
    """Complete structured investigation output produced by SHERLOCK."""

    model_config = ConfigDict(frozen=True)

    agent_name: Literal["sherlock"] = "sherlock"
    status: Literal["success", "failed"]
    intent: FraudIntent
    customer_scope: str
    currency: str
    investigation_id: str = ""
    customer_id: str | None = None
    transaction_id: str | None = None
    alert_id: str | None = None
    merchant_details: list[dict[str, Any]] = Field(default_factory=list)
    risk_level: InvestigationRiskLevel = InvestigationRiskLevel.LOW
    investigation_summary: str = ""
    indicators: list[AnomalyIndicator] = Field(default_factory=list)
    risk_assessment: RiskAssessment
    related_transaction_ids: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    data_source: str = "synthetic_fixture"
    is_mock: bool = True
    execution_metadata: dict[str, Any] = Field(default_factory=dict)
