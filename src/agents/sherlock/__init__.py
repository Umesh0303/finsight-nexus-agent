"""SHERLOCK Fraud Detection & Investigation Agent package."""

from src.agents.sherlock.agent import SherlockAgent
from src.agents.sherlock.classifier import FraudIntentClassifier
from src.agents.sherlock.data_provider import (
    FraudDataProvider,
    GatewayFraudDataProvider,
    SyntheticFraudFixtureSource,
)
from src.agents.sherlock.detectors import AnomalyDetector, DetectorThresholds
from src.agents.sherlock.risk_scorer import RiskScorer, RiskScoringConfig
from src.agents.sherlock.schemas import (
    AnomalyIndicator,
    FraudIntent,
    RiskAssessment,
    RiskTier,
    SherlockInvestigationResponse,
)

__all__ = [
    "AnomalyDetector",
    "AnomalyIndicator",
    "DetectorThresholds",
    "FraudDataProvider",
    "FraudIntent",
    "FraudIntentClassifier",
    "GatewayFraudDataProvider",
    "RiskAssessment",
    "RiskScorer",
    "RiskScoringConfig",
    "RiskTier",
    "SherlockAgent",
    "SherlockInvestigationResponse",
    "SyntheticFraudFixtureSource",
]
