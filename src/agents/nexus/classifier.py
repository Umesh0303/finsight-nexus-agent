"""Intent classification for NEXUS request routing."""

from src.agents.nexus.schemas import IntentCategory
from src.schemas.tasks import AgentName

_FINANCIAL_KEYWORDS = frozenset(
    {
        "balance",
        "balances",
        "spending",
        "spend",
        "cashflow",
        "financial",
        "transaction",
        "transactions",
        "trend",
        "trends",
        "kpi",
        "kpis",
        "savings",
        "income",
        "expense",
        "expenses",
        "period",
    }
)

_FRAUD_KEYWORDS = frozenset(
    {
        "fraud",
        "anomaly",
        "anomalies",
        "suspicious",
        "alert",
        "alerts",
        "velocity",
        "investigate",
        "investigation",
        "risk",
        "unauthorized",
        "chargeback",
        "scam",
    }
)

_BUSINESS_KEYWORDS = frozenset(
    {
        "merchant",
        "merchants",
        "revenue",
        "volume",
        "segment",
        "segments",
        "segmentation",
        "cohort",
        "cohorts",
        "business",
        "management",
        "comparison",
        "comparisons",
        "performance",
    }
)


class IntentClassifier:
    """Deterministic intent and candidate-agent classifier for Phase 3."""

    def classify(self, query: str) -> tuple[IntentCategory, list[AgentName]]:
        """Classify user query into an intent category and candidate sub-agents."""
        tokens = {word.strip(".,?!:;\"'()[]{}").lower() for word in query.split()}
        has_financial = bool(tokens & _FINANCIAL_KEYWORDS)
        has_fraud = bool(tokens & _FRAUD_KEYWORDS)
        has_business = bool(tokens & _BUSINESS_KEYWORDS)

        candidates: list[AgentName] = []
        if has_financial:
            candidates.append(AgentName.FINN)
        if has_fraud:
            candidates.append(AgentName.SHERLOCK)
        if has_business:
            candidates.append(AgentName.ATLAS)

        if len(candidates) > 1:
            return IntentCategory.MULTI_DOMAIN, candidates
        if has_financial:
            return IntentCategory.FINANCIAL_INTELLIGENCE, [AgentName.FINN]
        if has_fraud:
            return IntentCategory.FRAUD_INVESTIGATION, [AgentName.SHERLOCK]
        if has_business:
            return IntentCategory.BUSINESS_INTELLIGENCE, [AgentName.ATLAS]
        return IntentCategory.UNRELATED, []
