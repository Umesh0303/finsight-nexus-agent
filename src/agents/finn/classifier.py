"""Financial intent classification with optional Gemini hook and deterministic fallback."""

from pydantic import BaseModel

from src.agents.finn.schemas import FinancialIntent
from src.config.logging import get_logger
from src.integrations.interfaces import LLMClient

logger = get_logger(__name__)


class _LLMIntentOutput(BaseModel):
    intent: FinancialIntent


class FinancialIntentClassifier:
    """Classifies natural-language financial requests into FinancialIntent."""

    def __init__(
        self, *, llm_client: LLMClient | None = None, model: str = "gemini-2.5-flash"
    ) -> None:
        self._llm_client = llm_client
        self._model = model

    async def classify(self, query: str) -> FinancialIntent:
        """Classify financial request deterministically, with optional LLM disambiguation."""
        deterministic = self._classify_deterministic(query)
        if deterministic is not None:
            return deterministic

        if self._llm_client is not None:
            try:
                result = await self._llm_client.generate_structured(
                    model=self._model,
                    system_prompt=(
                        "Classify the financial question into one FinancialIntent enum value. "
                        "Do not invent numbers or customer data."
                    ),
                    user_prompt=query,
                    schema=_LLMIntentOutput,
                )
                if isinstance(result, _LLMIntentOutput):
                    return result.intent
            except Exception as exc:
                logger.warning("finn_llm_intent_fallback", exc_type=type(exc).__name__)

        return FinancialIntent.COMPREHENSIVE_REVIEW

    def _classify_deterministic(self, query: str) -> FinancialIntent | None:
        text = query.lower()
        if any(p in text for p in ("compare", "last month", "previous month", "period")):
            return FinancialIntent.PERIOD_COMPARISON
        if any(p in text for p in ("trend", "changed over", "last three months", "monthly")):
            if "cash flow" in text or "cashflow" in text:
                return FinancialIntent.CASH_FLOW_KPI
            return FinancialIntent.FINANCIAL_TRENDS
        if any(p in text for p in ("account balance", "account balances", "balances", "accounts")):
            return FinancialIntent.ACCOUNT_BALANCES
        if any(p in text for p in ("highest spending", "category", "categories")):
            return FinancialIntent.CATEGORY_BREAKDOWN
        if any(p in text for p in ("credit and debit", "cash flow", "cashflow", "net cash")):
            return FinancialIntent.CASH_FLOW_KPI
        if any(p in text for p in ("average transaction", "recent transactions", "transactions")):
            return FinancialIntent.TRANSACTION_SUMMARY
        if any(p in text for p in ("total spending", "spending", "spend")):
            return FinancialIntent.SPENDING_ANALYSIS
        return None
