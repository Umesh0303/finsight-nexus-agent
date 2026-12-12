"""Tests for FINN financial intent classification and Gemini fallback."""

from typing import Any

import pytest
from src.agents.finn.classifier import FinancialIntentClassifier
from src.agents.finn.schemas import FinancialIntent


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("What is my total spending this month?", FinancialIntent.SPENDING_ANALYSIS),
        ("Show my recent transactions.", FinancialIntent.TRANSACTION_SUMMARY),
        ("Compare my spending this month with last month.", FinancialIntent.PERIOD_COMPARISON),
        ("Which category has the highest spending?", FinancialIntent.CATEGORY_BREAKDOWN),
        ("What is my average transaction amount?", FinancialIntent.TRANSACTION_SUMMARY),
        ("Show my monthly cash flow.", FinancialIntent.CASH_FLOW_KPI),
        ("What is my total credit and debit amount?", FinancialIntent.CASH_FLOW_KPI),
        ("Analyze my account balances.", FinancialIntent.ACCOUNT_BALANCES),
        (
            "How has my spending changed over the last three months?",
            FinancialIntent.FINANCIAL_TRENDS,
        ),
    ],
)
async def test_financial_intent_classifier_recognizes_standard_queries(
    query: str, expected: FinancialIntent
) -> None:
    classifier = FinancialIntentClassifier()
    assert await classifier.classify(query) == expected


async def test_financial_intent_classifier_falls_back_when_gemini_fails() -> None:
    class _FailingLLM:
        async def generate_structured(
            self, *, model: str, system_prompt: str, user_prompt: str, schema: type[Any]
        ) -> Any:
            _ = (model, system_prompt, user_prompt, schema)
            raise RuntimeError("Gemini API unavailable")

    classifier = FinancialIntentClassifier(llm_client=_FailingLLM())
    result = await classifier.classify("Give me an overall view of the customer finances")
    assert result == FinancialIntent.COMPREHENSIVE_REVIEW
