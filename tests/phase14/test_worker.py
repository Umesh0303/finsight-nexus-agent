"""Tests for standalone NexusBackgroundWorker (fencing, revalidation, and recovery)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.db import StaleFencingTokenError
from src.data_access.postgres_repos import ClaimedTaskLease
from src.identity.models import DashboardRole, UserProfileRecord
from src.memory.task_store import TaskRecord
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import TaskStatus
from src.worker import NexusBackgroundWorker


class _FakeProfileReader:
    def __init__(self, profile: UserProfileRecord | None) -> None:
        self.profile = profile

    async def read_profile_status(self, *, user_id: UUID) -> UserProfileRecord | None:
        return self.profile


class _FakePostgresTaskRepo:
    def __init__(
        self,
        lease: ClaimedTaskLease | None,
        *,
        raise_stale_on_complete: bool = False,
    ) -> None:
        self._lease = lease
        self._raise_stale = raise_stale_on_complete
        self.completed_calls: list[dict[str, Any]] = []

    async def claim_next_task(
        self, *, worker_id: str, lease_seconds: int = 30
    ) -> ClaimedTaskLease | None:
        lease = self._lease
        self._lease = None
        return lease

    async def complete_task_with_fencing(
        self,
        *,
        task_id: UUID,
        fencing_token: int,
        status: TaskStatus,
        result: Any = None,
        error: str | None = None,
    ) -> TaskRecord:
        if self._raise_stale:
            raise StaleFencingTokenError("stale token")
        self.completed_calls.append(
            {
                "task_id": task_id,
                "fencing_token": fencing_token,
                "status": status,
                "result": result,
                "error": error,
            }
        )
        assert result is None or result.task_id == task_id
        return TaskRecord(
            task_id=task_id,
            owner_user_id=uuid4(),
            owner_role="admin",
            query="q",
            status=status,
        )


@pytest.mark.asyncio
async def test_worker_claims_revalidates_and_completes_task_with_fencing() -> None:
    user_id = uuid4()
    task_id = uuid4()
    now = datetime.now(UTC)
    lease = ClaimedTaskLease(
        task=TaskRecord(
            task_id=task_id,
            owner_user_id=user_id,
            owner_role=DashboardRole.ADMIN.value,
            query="Investigate suspicious fraud velocity alerts",
            customer_id=uuid4(),
            status=TaskStatus.RUNNING,
        ),
        fencing_token=7,
        attempts=1,
        lease_expires_at=now + timedelta(seconds=30),
    )
    repo = _FakePostgresTaskRepo(lease)
    audit = AuditService()
    orchestrator = NexusOrchestrator(permission_engine=PermissionEngine(audit_service=audit))
    worker = NexusBackgroundWorker(
        settings=Settings(_env_file=None),
        db=object(),  # type: ignore[arg-type]
        task_repo=repo,  # type: ignore[arg-type]
        audit_service=audit,
        orchestrator=orchestrator,
        profile_reader=_FakeProfileReader(
            UserProfileRecord(user_id=user_id, role="admin", account_status="active")
        ),
        worker_id="worker-test-1",
    )

    assert await worker.run_once() is True
    assert await worker.run_once() is False
    assert len(repo.completed_calls) == 1
    call = repo.completed_calls[0]
    assert call["task_id"] == task_id
    assert call["fencing_token"] == 7
    assert call["status"] == TaskStatus.COMPLETED
    assert call["result"].execution_trace.orchestrator.value == "nexus"


@pytest.mark.asyncio
async def test_worker_fails_closed_when_role_downgraded_or_fencing_stale() -> None:
    user_id = uuid4()
    task_id = uuid4()
    now = datetime.now(UTC)
    lease = ClaimedTaskLease(
        task=TaskRecord(
            task_id=task_id,
            owner_user_id=user_id,
            owner_role=DashboardRole.RISK_ANALYST.value,
            query="Investigate suspicious fraud velocity alerts",
            status=TaskStatus.RUNNING,
        ),
        fencing_token=9,
        attempts=1,
        lease_expires_at=now + timedelta(seconds=30),
    )
    repo = _FakePostgresTaskRepo(lease)
    audit = AuditService()
    orchestrator = NexusOrchestrator(permission_engine=PermissionEngine(audit_service=audit))
    worker = NexusBackgroundWorker(
        settings=Settings(_env_file=None),
        db=object(),  # type: ignore[arg-type]
        task_repo=repo,  # type: ignore[arg-type]
        audit_service=audit,
        orchestrator=orchestrator,
        profile_reader=_FakeProfileReader(
            UserProfileRecord(user_id=user_id, role="business_analyst", account_status="active")
        ),
    )

    assert await worker.run_once() is True
    assert len(repo.completed_calls) == 1
    assert repo.completed_calls[0]["status"] == TaskStatus.FAILED
    assert "revalidated" in (repo.completed_calls[0]["error"] or "")

    # Stale fencing token must not crash worker
    stale_repo = _FakePostgresTaskRepo(lease, raise_stale_on_complete=True)
    stale_worker = NexusBackgroundWorker(
        settings=Settings(_env_file=None),
        db=object(),  # type: ignore[arg-type]
        task_repo=stale_repo,  # type: ignore[arg-type]
        audit_service=audit,
        orchestrator=orchestrator,
        profile_reader=_FakeProfileReader(
            UserProfileRecord(user_id=user_id, role="risk_analyst", account_status="active")
        ),
    )
    assert await stale_worker.run_once() is True
    assert stale_repo.completed_calls == []
