"""In-memory repository for fraud investigation cases."""

from __future__ import annotations

from typing import Protocol

from src.fraud_cases.schemas import CaseStatus, FraudInvestigationCase


class FraudCaseRepository(Protocol):
    """Repository interface for SHERLOCK fraud case persistence."""

    def next_case_id(self) -> str: ...

    async def save(self, case: FraudInvestigationCase) -> None: ...

    async def get(self, case_id: str) -> FraudInvestigationCase | None: ...

    async def list_cases(
        self,
        *,
        customer_id: str | None = None,
        status: CaseStatus | None = None,
        limit: int = 50,
    ) -> list[FraudInvestigationCase]: ...


class InMemoryFraudCaseRepository:
    """Stores fraud investigation cases, verifications, reviews, and audit trails."""

    def __init__(self) -> None:
        self._cases: dict[str, FraudInvestigationCase] = {}
        self._seq: int = 0

    def next_case_id(self) -> str:
        """Generate a readable sequential case ID (e.g. CASE-001)."""
        self._seq += 1
        return f"CASE-{self._seq:03d}"

    async def save(self, case: FraudInvestigationCase) -> None:
        """Insert or update a fraud investigation case."""
        self._cases[case.case_id] = case

    async def get(self, case_id: str) -> FraudInvestigationCase | None:
        """Fetch a fraud investigation case by case_id."""
        return self._cases.get(case_id)

    async def list_cases(
        self,
        *,
        customer_id: str | None = None,
        status: CaseStatus | None = None,
        limit: int = 50,
    ) -> list[FraudInvestigationCase]:
        """List cases filtered optionally by customer_id and status."""
        results = list(self._cases.values())
        if customer_id is not None:
            results = [c for c in results if c.customer_id == customer_id]
        if status is not None:
            results = [c for c in results if c.status == status]
        results.sort(key=lambda c: c.updated_at, reverse=True)
        return results[:limit]
