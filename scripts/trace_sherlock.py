"""Trace the exact classification decision for the reported SHERLOCK query."""
from src.agents.nexus.classifier import (
    _BUSINESS_KEYWORDS,
    _EXPLICIT_FINANCIAL_ACTIONS,
    _FINANCIAL_CONTEXT_KEYWORDS,
    _FRAUD_KEYWORDS,
    _STRONG_FINANCIAL_KEYWORDS,
    _WEAK_FINANCIAL_KEYWORDS,
    IntentClassifier,
)

QUERY = (
    "Investigate suspicious transaction patterns in my authorized financial data. "
    "Identify unusual transactions, explain the anomalies, and provide evidence-based "
    "risk findings. Do not classify an anomaly as confirmed fraud without sufficient "
    "evidence."
)


def main() -> None:
    c = IntentClassifier()
    intent, agents = c.classify(QUERY)
    print("QUERY:", QUERY)
    print("INTENT:", intent.value)
    print("AGENTS:", [a.value for a in agents])
    print()
    tokens = {
        word.strip('.,?!:;"\'()[]{}').lower() for word in QUERY.split()
    }
    print("STRONG hits:", sorted(tokens & _STRONG_FINANCIAL_KEYWORDS))
    print("WEAK hits:  ", sorted(tokens & _WEAK_FINANCIAL_KEYWORDS))
    print("FIN context:", sorted(tokens & _FINANCIAL_CONTEXT_KEYWORDS))
    print("FIN actions:", sorted(tokens & _EXPLICIT_FINANCIAL_ACTIONS))
    print("FRAUD hits: ", sorted(tokens & _FRAUD_KEYWORDS))
    print("BIZ hits:   ", sorted(tokens & _BUSINESS_KEYWORDS))


if __name__ == "__main__":
    main()
