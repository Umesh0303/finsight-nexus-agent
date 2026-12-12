"""Deterministic, configurable risk scoring for SHERLOCK."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from src.agents.sherlock.detectors import DetectedSignal
from src.agents.sherlock.schemas import AnomalyIndicator, RiskAssessment, RiskTier

_Q2 = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class RiskScoringConfig:
    """Configurable weights, per-type caps, and tier thresholds for risk scoring."""

    weights_by_type: dict[str, Decimal] = field(
        default_factory=lambda: {
            "unusual_amount": Decimal("30.00"),
            "high_velocity": Decimal("25.00"),
            "potential_duplicate": Decimal("18.00"),
            "new_or_unusual_merchant": Decimal("12.00"),
            "unusual_timing": Decimal("10.00"),
        }
    )
    max_contribution_by_type: dict[str, Decimal] = field(
        default_factory=lambda: {
            "unusual_amount": Decimal("45.00"),
            "high_velocity": Decimal("25.00"),
            "potential_duplicate": Decimal("18.00"),
            "new_or_unusual_merchant": Decimal("12.00"),
            "unusual_timing": Decimal("10.00"),
        }
    )
    default_type_cap: Decimal = Decimal("20.00")
    repeat_decay: Decimal = Decimal("0.50")
    default_alert_weight: Decimal = Decimal("22.00")
    default_alert_cap: Decimal = Decimal("33.00")
    correlation_bonus: Decimal | None = None
    correlation_bonus_high: Decimal = Decimal("15.00")
    correlation_bonus_standard: Decimal = Decimal("7.50")
    moderate_threshold: Decimal = Decimal("25.00")
    elevated_threshold: Decimal = Decimal("50.00")
    high_threshold: Decimal = Decimal("75.00")


class RiskScorer:
    """Computes explainable, bounded risk scores from anomaly signals."""

    def __init__(self, config: RiskScoringConfig | None = None) -> None:
        self._cfg = config or RiskScoringConfig()

    def score(self, signals: list[DetectedSignal]) -> tuple[list[AnomalyIndicator], RiskAssessment]:
        """Convert DetectedSignals into capped AnomalyIndicators and RiskAssessment."""
        indicators: list[AnomalyIndicator] = []
        breakdown: dict[str, str] = {}
        accumulated_by_type: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        count_by_type: dict[str, int] = defaultdict(int)
        total = Decimal("0.00")

        for sig in signals:
            if sig.indicator_type.startswith("alert:"):
                base_weight = self._cfg.default_alert_weight
                type_cap = self._cfg.default_alert_cap
            else:
                base_weight = self._cfg.weights_by_type.get(sig.indicator_type, Decimal("10.00"))
                configured_cap = self._cfg.max_contribution_by_type.get(
                    sig.indicator_type, self._cfg.default_type_cap
                )
                type_cap = max(configured_cap, base_weight)

            occurrence = count_by_type[sig.indicator_type]
            count_by_type[sig.indicator_type] += 1
            decay_factor = self._cfg.repeat_decay**occurrence
            raw_contribution = (base_weight * decay_factor).quantize(_Q2, rounding=ROUND_HALF_UP)

            remaining_cap = max(Decimal("0.00"), type_cap - accumulated_by_type[sig.indicator_type])
            contribution = min(raw_contribution, remaining_cap).quantize(
                _Q2, rounding=ROUND_HALF_UP
            )
            accumulated_by_type[sig.indicator_type] += contribution

            sev: Literal["low", "medium", "high"] = (
                sig.severity if sig.severity in {"low", "medium", "high"} else "medium"  # type: ignore[assignment]
            )
            indicators.append(
                AnomalyIndicator(
                    indicator_id=sig.indicator_id,
                    indicator_type=sig.indicator_type,
                    severity=sev,
                    weight=base_weight,
                    score_contribution=contribution,
                    description=sig.description,
                    evidence_refs=sig.evidence_refs,
                )
            )
            breakdown[sig.indicator_id] = str(contribution)
            total += contribution

        distinct_types = {sig.indicator_type for sig in signals}
        multi_correlated = len(distinct_types) >= 2
        if multi_correlated:
            if self._cfg.correlation_bonus is not None:
                bonus = self._cfg.correlation_bonus.quantize(_Q2, rounding=ROUND_HALF_UP)
            else:
                has_high = any(sig.severity == "high" for sig in signals)
                bonus = (
                    self._cfg.correlation_bonus_high
                    if has_high
                    else self._cfg.correlation_bonus_standard
                ).quantize(_Q2, rounding=ROUND_HALF_UP)
            total += bonus
            breakdown["multi_indicator_correlation_bonus"] = str(bonus)

        capped = min(Decimal("100.00"), total).quantize(_Q2, rounding=ROUND_HALF_UP)
        if capped >= self._cfg.high_threshold:
            tier = RiskTier.HIGH
        elif capped >= self._cfg.elevated_threshold:
            tier = RiskTier.ELEVATED
        elif capped >= self._cfg.moderate_threshold:
            tier = RiskTier.MODERATE
        else:
            tier = RiskTier.LOW

        return indicators, RiskAssessment(
            risk_score=capped,
            risk_tier=tier,
            indicator_count=len(indicators),
            multi_indicator_correlation=multi_correlated,
            score_breakdown=breakdown,
        )
