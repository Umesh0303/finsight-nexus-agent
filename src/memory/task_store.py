"""Development-only in-memory task repository (non-persistent across restarts)."""

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from src.agents.nexus.schemas import AggregatedTaskResult, ExecutionPlan
from src.api.exceptions import AppError
from src.schemas.tasks import AgentName, TaskStatus


def compute_task_payload_fingerprint(*, query: str, customer_id: UUID | None) -> str:
    """Compute a deterministic SHA-256 fingerprint for idempotency payload comparison."""
    canonical = json.dumps(
        {
            "query": query,
            "customer_id": str(customer_id) if customer_id is not None else None,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class TaskRecord(BaseModel):
    """Stored state for an asynchronous NEXUS task."""

    task_id: UUID = Field(default_factory=uuid4)
    owner_user_id: UUID
    owner_role: str
    query: str
    customer_id: UUID | None = None
    idempotency_key: str | None = None
    payload_fingerprint: str = ""
    status: TaskStatus = TaskStatus.QUEUED
    selected_agents: list[AgentName] = Field(default_factory=list)
    plan: ExecutionPlan | None = None
    result: AggregatedTaskResult | None = None
    error: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TaskRepository(Protocol):
    """Persistence interface for async agent tasks (Postgres in future phases)."""

    async def create_task(
        self,
        *,
        owner_user_id: UUID,
        owner_role: str,
        query: str,
        customer_id: UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[TaskRecord, bool]: ...

    async def get_task(self, task_id: UUID) -> TaskRecord | None: ...

    async def update_task(
        self,
        task_id: UUID,
        *,
        status: TaskStatus | None = None,
        plan: ExecutionPlan | None = None,
        result: AggregatedTaskResult | None = None,
        error: str | None = None,
    ) -> TaskRecord | None: ...


class InMemoryTaskRepository:
    """In-memory task store for Phase 3 development/testing only (non-persistent)."""

    def __init__(self) -> None:
        self._tasks: dict[UUID, TaskRecord] = {}
        self._idempotency_index: dict[tuple[UUID, str], UUID] = {}
        self._lock = asyncio.Lock()

    async def create_task(
        self,
        *,
        owner_user_id: UUID,
        owner_role: str,
        query: str,
        customer_id: UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[TaskRecord, bool]:
        """Create a task atomically or return existing task if key & payload match."""
        fingerprint = compute_task_payload_fingerprint(query=query, customer_id=customer_id)
        async with self._lock:
            if idempotency_key:
                existing_id = self._idempotency_index.get((owner_user_id, idempotency_key))
                if existing_id is not None and existing_id in self._tasks:
                    existing = self._tasks[existing_id]
                    if existing.payload_fingerprint != fingerprint:
                        raise AppError(
                            "Idempotency key was already used with a different request payload.",
                            status_code=409,
                            error_code="idempotency_key_conflict",
                        )
                    return existing, False

            record = TaskRecord(
                owner_user_id=owner_user_id,
                owner_role=owner_role,
                query=query,
                customer_id=customer_id,
                idempotency_key=idempotency_key,
                payload_fingerprint=fingerprint,
            )
            self._tasks[record.task_id] = record
            if idempotency_key:
                self._idempotency_index[(owner_user_id, idempotency_key)] = record.task_id
            return record, True

    async def get_task(self, task_id: UUID) -> TaskRecord | None:
        async with self._lock:
            return self._tasks.get(task_id)

    async def update_task(
        self,
        task_id: UUID,
        *,
        status: TaskStatus | None = None,
        plan: ExecutionPlan | None = None,
        result: AggregatedTaskResult | None = None,
        error: str | None = None,
    ) -> TaskRecord | None:
        async with self._lock:
            existing = self._tasks.get(task_id)
            if existing is None:
                return None
            updates: dict[str, object] = {"updated_at": datetime.now(UTC)}
            if status is not None:
                updates["status"] = status
            if plan is not None:
                updates["plan"] = plan
                updates["selected_agents"] = plan.selected_agents
            if result is not None:
                updates["result"] = result
            if error is not None:
                updates["error"] = error
            updated = existing.model_copy(update=updates)
            self._tasks[task_id] = updated
            return updated
