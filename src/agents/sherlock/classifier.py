"""Fraud intent classification with optional Gemini hook and deterministic fallback."""

from pydantic import BaseModel

from src.agents.sherlock.schemas import FraudIntent
from src.config.logging import get_logger
from src.integrations.interfaces import LLMClient

logger = get_logger(__name__)


class _LLMFraudIntentOutput(BaseModel):
    intent: FraudIntent


class FraudIntentClassifier:
    """Classifies fraud & anomaly requests into FraudIntent deterministically."""

    def __init__(
        self, *, llm_client: LLMClient | None = None, model: str = "gemini-2.5-flash"
    ) -> None:
        self._llm_client = llm_client
        self._model = model

    async def classify(self, query: str) -> FraudIntent:
        """Classify fraud investigation request with safe fallback."""
        deterministic = self._classify_deterministic(query)
        if deterministic is not None:
            return deterministic

        if self._llm_client is not None:
            try:
                result = await self._llm_client.generate_structured(
                    model=self._model,
                    system_prompt=(
                        "Classify the fraud/anomaly query into one FraudIntent enum value. "
                        "Do not compute risk scores or invent facts."
                    ),
                    user_prompt=query,
                    schema=_LLMFraudIntentOutput,
                )
                if isinstance(result, _LLMFraudIntentOutput):
                    return result.intent
            except Exception as exc:
                logger.warning("sherlock_llm_intent_fallback", exc_type=type(exc).__name__)

        return FraudIntent.COMPREHENSIVE_INVESTIGATION

    def _classify_deterministic(self, query: str) -> FraudIntent | None:
        text = query.lower()
        if any(p in text for p in ("velocity", "frequency", "burst", "rapid")):
            return FraudIntent.VELOCITY_ANALYSIS
        if any(p in text for p in ("duplicate", "repeated", "double charge")):
            return FraudIntent.DUPLICATE_CHECK
        if any(p in text for p in ("alert", "alerts", "case")):
            return FraudIntent.ALERT_INVESTIGATION
        if any(p in text for p in ("baseline", "pattern change", "sudden change")):
            return FraudIntent.BASELINE_DEVIATION
        if any(p in text for p in ("anomaly", "anomalies", "unusual", "suspicious")):
            return FraudIntent.ANOMALY_SCAN
        return None
