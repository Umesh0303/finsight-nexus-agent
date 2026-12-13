"""Storage abstractions and in-memory repository for Phase 8 execution outcomes."""

import asyncio
from typing import Protocol
from uuid import UUID

from src.execution.schemas import ExecutionOutcome


class ExecutionRepository(Protocol):
    """Persistence abstraction for ExecutionOutcome records."""

    async def save(self, outcome: ExecutionOutcome) -> None: ...

    async def get_by_action_id(self, action_id: UUID) -> ExecutionOutcome | None: ...

    async def get_by_idempotency_key(
        self, idempotency_key: str
    ) -> ExecutionOutcome | None: ...


class InMemoryExecutionRepository:
    """Concurrency-safe in-memory execution store for Phase 8 development and tests."""

    def __init__(self) -> None:
        self._by_action_id: dict[UUID, ExecutionOutcome] = {}
        self._action_id_by_idem_key: dict[str, UUID] = {}
        self._lock = asyncio.Lock()

    async def save(self, outcome: ExecutionOutcome) -> None:
        async with self._lock:
            self._by_action_id[outcome.action_id] = outcome
            self._action_id_by_idem_key[outcome.idempotency_key] = outcome.action_id

    async def get_by_action_id(self, action_id: UUID) -> ExecutionOutcome | None:
        async with self._lock:
            return self._by_action_id.get(action_id)

    async def get_by_idempotency_key(
        self, idempotency_key: str
    ) -> ExecutionOutcome | None:
        async with self._lock:
            action_id = self._action_id_by_idem_key.get(idempotency_key)
            if action_id is None:
                return None
            return self._by_action_id.get(action_id)
