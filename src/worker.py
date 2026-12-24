"""Standalone durable background worker for PostgreSQL-backed NEXUS task execution."""

from __future__ import annotations

import asyncio
import contextlib
import signal
from typing import Protocol
from uuid import UUID, uuid4

from psycopg import sql

from src.agents.nexus.orchestrator import NexusOrchestrator
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.logging import configure_logging, get_logger
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase, StaleFencingTokenError
from src.data_access.postgres_repos import PostgresAuditRepository, PostgresTaskRepository
from src.identity.models import (
    ROLE_TO_SCOPE,
    DashboardRole,
    DataScope,
    IdentityContext,
    UserProfileRecord,
    normalize_profile_role,
)
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import TaskStatus

logger = get_logger(__name__)


class WorkerProfileReader(Protocol):
    """Trusted server-side profile status lookup for worker identity revalidation."""

    async def read_profile_status(self, *, user_id: UUID) -> UserProfileRecord | None: ...


class PostgresWorkerProfileReader:
    """Reads public.profiles status via agent_system.read_user_profile_status(UUID)."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    async def read_profile_status(self, *, user_id: UUID) -> UserProfileRecord | None:
        async with self._db.unit_of_work(is_worker=True) as uow:
            query = sql.SQL(
                "SELECT user_id, role, account_status "
                "FROM {schema}.read_user_profile_status(%s)"
            ).format(schema=sql.Identifier(self._db.schema))
            cur = await uow.conn.execute(query, (user_id,))
            row = await cur.fetchone()
            if row is None:
                return None
            return UserProfileRecord(
                user_id=UUID(str(row["user_id"])),
                role=str(row["role"]),
                account_status=str(row["account_status"]),
            )


class NexusBackgroundWorker:
    """Durable, fencing-token-protected background task worker."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: PostgresDatabase,
        task_repo: PostgresTaskRepository,
        audit_service: AuditService,
        orchestrator: NexusOrchestrator,
        profile_reader: WorkerProfileReader,
        worker_id: str | None = None,
        lease_seconds: int = 30,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        self._settings = settings
        self._db = db
        self._task_repo = task_repo
        self._audit = audit_service
        self._orchestrator = orchestrator
        self._profile_reader = profile_reader
        self._worker_id = worker_id or f"nexus-worker-{uuid4().hex[:8]}"
        self._lease_seconds = lease_seconds
        self._poll_interval_seconds = poll_interval_seconds
        self._stop_event = asyncio.Event()

    def request_stop(self) -> None:
        """Signal the worker loop to exit gracefully after the current iteration."""
        self._stop_event.set()

    async def _revalidate_task_identity(
        self, *, user_id: UUID, expected_role: str, request_id: str
    ) -> IdentityContext | None:
        """Re-resolve current server-side profile and enforce active, matching role/scope."""
        profile = await self._profile_reader.read_profile_status(user_id=user_id)
        if profile is None:
            return None
        normalized_status = profile.account_status.strip().lower()
        allowed_statuses = {
            s.strip().lower() for s in self._settings.supabase_active_account_statuses
        }
        if normalized_status not in allowed_statuses:
            return None
        try:
            current_role = normalize_profile_role(profile.role)
        except ValueError:
            return None
        if current_role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}:
            return None
        if current_role.value != expected_role:
            return None
        scope = ROLE_TO_SCOPE.get(current_role, DataScope.NONE)
        if scope == DataScope.NONE:
            return None
        return IdentityContext(
            user_id=user_id,
            role=current_role,
            account_status=normalized_status,
            auth_method="worker_revalidation",
            request_id=request_id,
            authorized_scope=scope,
        )

    async def run_once(self) -> bool:
        """Claim and execute at most one queued or lease-expired task; returns True if claimed."""
        lease = await self._task_repo.claim_next_task(
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
        )
        if lease is None:
            return False

        task = lease.task
        request_id = f"worker-{task.task_id}"
        try:
            identity = await self._revalidate_task_identity(
                user_id=task.owner_user_id,
                expected_role=task.owner_role,
                request_id=request_id,
            )
            if identity is None:
                await self._task_repo.complete_task_with_fencing(
                    task_id=task.task_id,
                    fencing_token=lease.fencing_token,
                    status=TaskStatus.FAILED,
                    error="Task owner authorization could not be revalidated.",
                )
                await self._audit.record(
                    request_id=request_id,
                    event_type=AuditEventType.TASK_FAILED,
                    access_decision="DENY",
                    reason_code="worker_identity_revalidation_failed",
                    user_id=task.owner_user_id,
                    canonical_role=task.owner_role,
                    metadata={"task_id": str(task.task_id), "worker_id": self._worker_id},
                )
                return True

            final_status, _plan, result, error = await self._orchestrator.run_task(
                task_id=task.task_id,
                identity=identity,
                query=task.query,
                customer_id=task.customer_id,
            )
            persisted_status = (
                TaskStatus.COMPLETED
                if final_status == TaskStatus.COMPLETED
                else TaskStatus.FAILED
            )
            await self._task_repo.complete_task_with_fencing(
                task_id=task.task_id,
                fencing_token=lease.fencing_token,
                status=persisted_status,
                result=result,
                error=error,
            )
            await self._audit.record(
                request_id=request_id,
                event_type=(
                    AuditEventType.TASK_COMPLETED
                    if persisted_status == TaskStatus.COMPLETED
                    else AuditEventType.TASK_FAILED
                ),
                access_decision="ALLOW" if persisted_status == TaskStatus.COMPLETED else "INFO",
                reason_code=f"worker_task_{persisted_status.value}",
                user_id=identity.user_id,
                canonical_role=identity.role.value,
                metadata={"task_id": str(task.task_id), "worker_id": self._worker_id},
            )
        except StaleFencingTokenError:
            logger.warning(
                "worker_stale_fencing_token",
                task_id=str(task.task_id),
                fencing_token=lease.fencing_token,
                worker_id=self._worker_id,
            )
        except Exception as exc:
            logger.exception(
                "worker_task_execution_failed",
                task_id=str(task.task_id),
                worker_id=self._worker_id,
            )
            with contextlib.suppress(StaleFencingTokenError):
                await self._task_repo.complete_task_with_fencing(
                    task_id=task.task_id,
                    fencing_token=lease.fencing_token,
                    status=TaskStatus.FAILED,
                    error=f"Worker execution failed: {type(exc).__name__}",
                )
        return True

    async def run_forever(self) -> None:
        """Poll for claimed tasks until stopped."""
        while not self._stop_event.is_set():
            did_work = await self.run_once()
            if not did_work:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=self._poll_interval_seconds
                    )


async def _run_worker_main() -> None:
    settings = Settings(_env_file=None)
    configure_logging(log_level=settings.log_level, log_json=settings.log_json)
    if settings.persistence_backend != "postgres":
        raise RuntimeError("NexusBackgroundWorker requires PERSISTENCE_BACKEND='postgres'.")

    db = PostgresDatabase(settings, role="worker")
    await db.open()
    try:
        role_name = await db.verify_non_privileged_runtime_role()
        logger.info("worker_started", runtime_role=role_name)
        audit_service = AuditService(repository=PostgresAuditRepository(db))
        orchestrator = NexusOrchestrator(
            permission_engine=PermissionEngine(audit_service=audit_service),
            settings=settings,
        )
        worker = NexusBackgroundWorker(
            settings=settings,
            db=db,
            task_repo=PostgresTaskRepository(db),
            audit_service=audit_service,
            orchestrator=orchestrator,
            profile_reader=PostgresWorkerProfileReader(db),
        )
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, worker.request_stop)
        await worker.run_forever()
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(_run_worker_main())
