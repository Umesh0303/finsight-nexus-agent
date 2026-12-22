"""Audit persistence interfaces, in-memory append-only store, and audit service."""

import asyncio
from typing import Any, Literal, Protocol
from uuid import UUID

from src.audit.models import AuditEvent, AuditEventType
from src.config.logging import get_logger

logger = get_logger(__name__)


class AuditRepository(Protocol):
    """Append-only persistence interface for agent_system.audit_logs."""

    async def append_event(self, event: AuditEvent) -> None: ...

    async def query_events(
        self,
        *,
        user_id: UUID | None = None,
        event_type: AuditEventType | None = None,
        task_id: UUID | str | None = None,
        limit: int = 50,
        offset: int = 0,
        ascending: bool = False,
    ) -> list[AuditEvent]: ...


class InMemoryAuditRepository:
    """Append-only in-memory audit store for Phase 2 testing and local execution."""

    def __init__(self) -> None:
        self._events: list[AuditEvent] = []
        self._lock = asyncio.Lock()

    async def append_event(self, event: AuditEvent) -> None:
        async with self._lock:
            self._events.append(event)

    async def query_events(
        self,
        *,
        user_id: UUID | None = None,
        event_type: AuditEventType | None = None,
        task_id: UUID | str | None = None,
        limit: int = 50,
        offset: int = 0,
        ascending: bool = False,
    ) -> list[AuditEvent]:
        async with self._lock:
            items = list(self._events)
        if user_id is not None:
            items = [item for item in items if item.user_id == user_id]
        if event_type is not None:
            items = [item for item in items if item.event_type == event_type]
        if task_id is not None:
            task_id_str = str(task_id)
            items = [item for item in items if str(item.metadata.get("task_id", "")) == task_id_str]
        ordered = items if ascending else list(reversed(items))
        safe_offset = max(0, offset)
        safe_limit = max(0, limit)
        return ordered[safe_offset : safe_offset + safe_limit]


class AuditService:
    """Centralized security audit logger."""

    def __init__(self, repository: AuditRepository | None = None) -> None:
        self._repository: AuditRepository = repository or InMemoryAuditRepository()

    @property
    def repository(self) -> AuditRepository:
        return self._repository

    async def record(
        self,
        *,
        request_id: str,
        event_type: AuditEventType,
        access_decision: Literal["ALLOW", "DENY", "INFO"],
        reason_code: str,
        user_id: UUID | None = None,
        canonical_role: str | None = None,
        requesting_agent: str | None = None,
        requested_tool: str | None = None,
        customer_ref: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AuditEvent:
        """Create, log, and persist a sanitized immutable audit event."""
        event = AuditEvent(
            request_id=request_id,
            event_type=event_type,
            user_id=user_id,
            canonical_role=canonical_role,
            requesting_agent=requesting_agent,
            requested_tool=requested_tool,
            customer_ref=customer_ref,
            access_decision=access_decision,
            reason_code=reason_code,
            metadata=metadata or {},
        )
        await self._repository.append_event(event)
        logger.info(
            "security_audit_event",
            event_id=str(event.event_id),
            event_type=event.event_type.value,
            access_decision=event.access_decision,
            reason_code=event.reason_code,
            request_id=event.request_id,
            user_id=str(event.user_id) if event.user_id else None,
            canonical_role=event.canonical_role,
            requesting_agent=event.requesting_agent,
            requested_tool=event.requested_tool,
        )
        return event

    async def list_events(
        self,
        *,
        user_id: UUID | None = None,
        event_type: AuditEventType | None = None,
        task_id: UUID | str | None = None,
        limit: int = 50,
        offset: int = 0,
        ascending: bool = False,
    ) -> list[AuditEvent]:
        """Query persisted audit events."""
        return await self._repository.query_events(
            user_id=user_id,
            event_type=event_type,
            task_id=task_id,
            limit=limit,
            offset=offset,
            ascending=ascending,
        )

    async def list_task_events(
        self,
        *,
        task_id: UUID | str,
        user_id: UUID | None = None,
        limit: int = 200,
        offset: int = 0,
        ascending: bool = True,
    ) -> list[AuditEvent]:
        """Query persisted audit events scoped to a single task_id."""
        return await self._repository.query_events(
            user_id=user_id,
            task_id=str(task_id),
            limit=limit,
            offset=offset,
            ascending=ascending,
        )
