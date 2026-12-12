"""LangGraph orchestration interfaces (implemented in Phase 3+)."""

from typing import Any, Protocol
from uuid import UUID

from src.identity.interfaces import AuthenticatedUser


class OrchestratorRunner(Protocol):
    """Contract for asynchronous LangGraph multi-agent task orchestration."""

    async def enqueue_task(
        self, *, request_id: UUID, user: AuthenticatedUser, query: str
    ) -> None: ...

    async def get_task_state(self, *, request_id: UUID) -> dict[str, Any] | None: ...
