"""Storage abstractions and in-memory repository for Phase 8 approval requests."""

import asyncio
from typing import Protocol
from uuid import UUID

from src.approvals.schemas import ApprovalRequest
from src.execution.schemas import ActionProposal


class ApprovalRepository(Protocol):
    """Persistence abstraction for ActionProposal and ApprovalRequest records."""

    async def create(
        self, proposal: ActionProposal, approval_request: ApprovalRequest
    ) -> None: ...

    async def get_by_action_id(
        self, action_id: UUID
    ) -> tuple[ActionProposal, ApprovalRequest] | None: ...

    async def get_by_idempotency_key(
        self, idempotency_key: str
    ) -> tuple[ActionProposal, ApprovalRequest] | None: ...

    async def list_by_task_id(
        self, task_id: UUID
    ) -> list[tuple[ActionProposal, ApprovalRequest]]: ...

    async def update_approval(
        self, action_id: UUID, approval_request: ApprovalRequest
    ) -> None: ...


class InMemoryApprovalRepository:
    """Concurrency-safe in-memory approval store for Phase 8 development and tests."""

    def __init__(self) -> None:
        self._by_action_id: dict[UUID, tuple[ActionProposal, ApprovalRequest]] = {}
        self._action_id_by_idem_key: dict[str, UUID] = {}
        self._lock = asyncio.Lock()

    async def create(
        self, proposal: ActionProposal, approval_request: ApprovalRequest
    ) -> None:
        async with self._lock:
            if proposal.action_id in self._by_action_id:
                raise ValueError(f"Duplicate action_id '{proposal.action_id}'.")
            if proposal.idempotency_key in self._action_id_by_idem_key:
                raise ValueError(f"Duplicate idempotency_key '{proposal.idempotency_key}'.")
            self._by_action_id[proposal.action_id] = (proposal, approval_request)
            self._action_id_by_idem_key[proposal.idempotency_key] = proposal.action_id

    async def get_by_action_id(
        self, action_id: UUID
    ) -> tuple[ActionProposal, ApprovalRequest] | None:
        async with self._lock:
            return self._by_action_id.get(action_id)

    async def get_by_idempotency_key(
        self, idempotency_key: str
    ) -> tuple[ActionProposal, ApprovalRequest] | None:
        async with self._lock:
            action_id = self._action_id_by_idem_key.get(idempotency_key)
            if action_id is None:
                return None
            return self._by_action_id.get(action_id)

    async def list_by_task_id(
        self, task_id: UUID
    ) -> list[tuple[ActionProposal, ApprovalRequest]]:
        async with self._lock:
            return [
                pair for pair in self._by_action_id.values() if pair[0].task_id == task_id
            ]

    async def update_approval(
        self, action_id: UUID, approval_request: ApprovalRequest
    ) -> None:
        async with self._lock:
            existing = self._by_action_id.get(action_id)
            if existing is None:
                raise KeyError(f"Unknown action_id '{action_id}'.")
            self._by_action_id[action_id] = (existing[0], approval_request)
