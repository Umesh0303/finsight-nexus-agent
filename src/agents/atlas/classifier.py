"""Business intent classification with optional Gemini hook and deterministic fallback."""

from pydantic import BaseModel

from src.agents.atlas.schemas import BusinessIntent
from src.config.logging import get_logger
from src.integrations.interfaces import LLMClient

logger = get_logger(__name__)


class _LLMBusinessIntentOutput(BaseModel):
    intent: BusinessIntent


class BusinessIntentClassifier:
    """Classifies business intelligence requests into BusinessIntent deterministically."""

    def __init__(
        self, *, llm_client: LLMClient | None = None, model: str = "gemini-2.5-flash"
    ) -> None:
        self._llm_client = llm_client
        self._model = model

    async def classify(self, query: str) -> BusinessIntent:
        """Classify business query deterministically, with optional LLM fallback."""
        deterministic = self._classify_deterministic(query)
        if deterministic is not None:
            return deterministic

        if self._llm_client is not None:
            try:
                result = await self._llm_client.generate_structured(
                    model=self._model,
                    system_prompt=(
                        "Classify the business analytics query into one BusinessIntent enum value. "
                        "Do not invent KPIs or permissions."
                    ),
                    user_prompt=query,
                    schema=_LLMBusinessIntentOutput,
                )
                if isinstance(result, _LLMBusinessIntentOutput):
                    return result.intent
            except Exception as exc:
                logger.warning("atlas_llm_intent_fallback", exc_type=type(exc).__name__)

        return BusinessIntent.GENERAL_BUSINESS_QUERY

    def _classify_deterministic(self, query: str) -> BusinessIntent | None:
        text = query.lower()
        if any(p in text for p in ("segment", "segments", "segmentation", "cohort")):
            return BusinessIntent.CUSTOMER_SEGMENTATION
        if any(p in text for p in ("success rate", "failure rate", "failed transactions")):
            return BusinessIntent.TRANSACTION_SUCCESS_RATE
        if any(p in text for p in ("settlement", "settled amount", "payout")):
            return BusinessIntent.SETTLEMENT_ANALYSIS
        if any(p in text for p in ("trend", "trends", "period")):
            return BusinessIntent.BUSINESS_TRENDS
        if any(p in text for p in ("revenue", "sales")):
            return BusinessIntent.REVENUE_ANALYSIS
        if any(p in text for p in ("compare merchant", "merchant comparison", "rank merchant")):
            return BusinessIntent.MERCHANT_COMPARISON
        if any(
            p in text for p in ("merchant performance", "top merchant", "merchants", "merchant")
        ):
            return BusinessIntent.MERCHANT_PERFORMANCE
        if any(p in text for p in ("transaction volume", "volume")):
            return BusinessIntent.TRANSACTION_VOLUME
        return None
