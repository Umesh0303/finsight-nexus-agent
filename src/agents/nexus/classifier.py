"""Intent classification for NEXUS request routing."""

from src.agents.nexus.schemas import IntentCategory
from src.schemas.tasks import AgentName

_STRONG_FINANCIAL_KEYWORDS = frozenset(
    {
        "balance",
        "balances",
        "spending",
        "spend",
        "cashflow",
        "cash",
        "flow",
        "kpi",
        "kpis",
        "savings",
        "income",
        "expense",
        "expenses",
        "period",
        "recurring",
        "forecast",
        "budget",
    }
)

_WEAK_FINANCIAL_KEYWORDS = frozenset({"transaction", "transactions"})
_FINANCIAL_CONTEXT_KEYWORDS = frozenset({"financial", "finance", "account", "accounts"})
_EXPLICIT_FINANCIAL_ACTIONS = frozenset(
    {
        "analyze",
        "analysis",
        "calculate",
        "forecast",
        "budget",
        "summarize",
        "summary",
        "monthly",
        "report",
        "show",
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
        "case",
        "cases",
        "escalate",
        "unusual",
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
        "dashboard",
        "dashboards",
        "chart",
        "charts",
    }
)


class IntentClassifier:
    """Deterministic intent and candidate-agent classifier for Phase 3."""

    def classify(self, query: str) -> tuple[IntentCategory, list[AgentName]]:
        """Classify user query into an intent category and candidate sub-agents."""
        tokens = {word.strip(".,?!:;\"'()[]{}").lower() for word in query.split()}
        has_substantial_financial = bool(tokens & _STRONG_FINANCIAL_KEYWORDS)
        has_weak_financial = bool(tokens & _WEAK_FINANCIAL_KEYWORDS)
        has_explicit_financial_action = bool(tokens & _EXPLICIT_FINANCIAL_ACTIONS)
        has_financial_context = bool(tokens & _FINANCIAL_CONTEXT_KEYWORDS)
        has_fraud = bool(tokens & _FRAUD_KEYWORDS)
        has_business = bool(tokens & _BUSINESS_KEYWORDS)
        has_explicit_financial = has_substantial_financial or (
            has_explicit_financial_action
            and has_financial_context
        )

        candidates: list[AgentName] = []
        if has_explicit_financial:
            candidates.append(AgentName.FINN)
        if has_fraud:
            candidates.append(AgentName.SHERLOCK)
        if has_business:
            candidates.append(AgentName.ATLAS)

        if len(candidates) > 1:
            return IntentCategory.MULTI_DOMAIN, candidates
        if has_explicit_financial and not has_fraud and not has_business:
            return IntentCategory.FINANCIAL_INTELLIGENCE, [AgentName.FINN]
        if has_weak_financial and not has_fraud and not has_business:
            # e.g. "review my transaction history" -> financial intelligence
            return IntentCategory.FINANCIAL_INTELLIGENCE, [AgentName.FINN]
        if has_fraud:
            return IntentCategory.FRAUD_INVESTIGATION, [AgentName.SHERLOCK]
        if has_business:
            return IntentCategory.BUSINESS_INTELLIGENCE, [AgentName.ATLAS]
        return IntentCategory.UNRELATED, []
