"""PostgreSQL repository adapters for Milestone 1 (authoritative agent_system persistence)."""

import inspect
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from psycopg import sql
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from src.agents.nexus.schemas import AggregatedTaskResult, ExecutionPlan
from src.api.exceptions import AppError
from src.approvals.schemas import ApprovalRequest
from src.audit.models import AuditEvent, AuditEventType
from src.data_access.db import (
    InvalidStateTransitionError,
    PostgresDatabase,
    StaleFencingTokenError,
)
from src.execution.schemas import ActionProposal, ExecutionOutcome
from src.execution.verifier import VerificationRecord
from src.identity.models import DashboardRole, DataScope, normalize_profile_role
from src.memory.task_store import (
    TaskRecord,
    compute_task_payload_fingerprint,
    is_task_access_authorized,
)
from src.schemas.tasks import AgentName, TaskStatus

_MAX_OUTBOX_ATTEMPTS = 10


def _q(schema: str, query: str) -> sql.Composed:
    """Safely format a parameterized SQL template with a validated schema Identifier."""
    return sql.SQL(query).format(schema=sql.Identifier(schema))


@dataclass(frozen=True)
class ClaimedTaskLease:
    """Authoritative task lease claimed by a worker with a durable fencing token."""

    task: TaskRecord
    fencing_token: int
    attempts: int
    lease_expires_at: datetime


@dataclass(frozen=True)
class OutboxRecord:
    """Durable transactional outbox row for task dispatch."""

    outbox_id: UUID
    task_id: UUID
    status: str
    attempts: int
    next_retry_at: datetime
    published_at: datetime | None
    acknowledged_at: datetime | None


def _row_to_task_record(row: dict[str, Any]) -> TaskRecord:
    selected = [AgentName(a) for a in (row.get("selected_agents") or [])]
    plan = (
        ExecutionPlan.model_validate(row["plan_json"])
        if row.get("plan_json") is not None
        else None
    )
    result = (
        AggregatedTaskResult.model_validate(row["result_json"])
        if row.get("result_json") is not None
        else None
    )
    return TaskRecord(
        task_id=row["task_id"],
        owner_user_id=row["owner_user_id"],
        owner_role=str(row["owner_role"]),
        query=str(row["query"]),
        customer_id=row.get("customer_id"),
        idempotency_key=row.get("idempotency_key"),
        payload_fingerprint=str(row["payload_fingerprint"]),
        status=TaskStatus(str(row["status"])),
        selected_agents=selected,
        plan=plan,
        result=result,
        error=row.get("error"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _open_uow(
    db: PostgresDatabase,
    *,
    actor_user_id: UUID | None = None,
    actor_role: str | None = None,
    actor_scope: str | None = None,
    actor_customer_id: str | None = None,
    is_worker: bool = False,
) -> Any:
    """Open a UnitOfWork with actor context (falls back cleanly for minimal test stubs)."""
    sig = inspect.signature(db.unit_of_work)
    if "actor_user_id" in sig.parameters:
        return db.unit_of_work(
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            actor_scope=actor_scope,
            actor_customer_id=actor_customer_id,
            is_worker=is_worker,
        )
    return db.unit_of_work()


class PostgresTaskRepository:
    """PostgreSQL TaskRepository with atomic outbox creation and fencing-token claiming."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    async def create_task(
        self,
        *,
        owner_user_id: UUID,
        owner_role: str,
        query: str,
        customer_id: str | UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[TaskRecord, bool]:
        """Atomically insert agent_tasks, task_execution_states, and task_outbox."""
        fingerprint = compute_task_payload_fingerprint(query=query, customer_id=customer_id)
        now = datetime.now(UTC)
        task_id = uuid4()
        outbox_id = uuid4()
        normalized_owner_role = normalize_profile_role(owner_role).value

        db_role = getattr(self._db, "role", "api")
        async with _open_uow(
            self._db,
            actor_user_id=owner_user_id,
            actor_role=normalized_owner_role,
            actor_customer_id=(str(customer_id) if customer_id is not None else None),
            is_worker=(db_role == "worker"),
        ) as uow:
            if idempotency_key:
                cur = await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        SELECT * FROM {schema}.agent_tasks
                        WHERE owner_user_id = %s AND idempotency_key = %s
                        """,
                    ),
                    (owner_user_id, idempotency_key),
                )
                existing = await cur.fetchone()
                if existing is not None:
                    if (
                        str(existing["payload_fingerprint"]) != fingerprint
                        or str(existing["owner_role"]) != owner_role
                    ):
                        raise AppError(
                            "Idempotency key has already been used with a different context.",
                            status_code=409,
                            error_code="idempotency_payload_mismatch",
                        )
                    return _row_to_task_record(existing), False

            try:
                cur = await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        INSERT INTO {schema}.agent_tasks (
                            task_id, owner_user_id, owner_role, query, customer_id,
                            idempotency_key, payload_fingerprint, status,
                            selected_agents, created_at, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING *
                        """,
                    ),
                    (
                        task_id,
                        owner_user_id,
                        owner_role,
                        query,
                        str(customer_id) if customer_id is not None else None,
                        idempotency_key,
                        fingerprint,
                        TaskStatus.QUEUED.value,
                        Jsonb([]),
                        now,
                        now,
                    ),
                )
                inserted = await cur.fetchone()
                await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        INSERT INTO {schema}.task_execution_states (
                            task_id, status, worker_id, fencing_token, attempts, updated_at
                        )
                        VALUES (%s, 'queued', NULL, 0, 0, %s)
                        """,
                    ),
                    (task_id, now),
                )
                await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        INSERT INTO {schema}.task_outbox (
                            outbox_id, task_id, status, attempts, next_retry_at, created_at
                        )
                        VALUES (%s, %s, 'pending', 0, %s, %s)
                        """,
                    ),
                    (outbox_id, task_id, now, now),
                )
            except UniqueViolation as exc:
                await uow.conn.rollback()
                if idempotency_key:
                    cur2 = await uow.conn.execute(
                        _q(
                            self._db.schema,
                            """
                            SELECT * FROM {schema}.agent_tasks
                            WHERE owner_user_id = %s AND idempotency_key = %s
                            """,
                        ),
                        (owner_user_id, idempotency_key),
                    )
                    existing2 = await cur2.fetchone()
                    if existing2 is not None:
                        if (
                            str(existing2["payload_fingerprint"]) != fingerprint
                            or str(existing2["owner_role"]) != owner_role
                        ):
                            raise AppError(
                                "Idempotency key has already been used with a different context.",
                                status_code=409,
                                error_code="idempotency_payload_mismatch",
                            ) from exc
                        return _row_to_task_record(existing2), False
                raise

            assert inserted is not None
            return _row_to_task_record(inserted), True

    async def get_task(
        self,
        task_id: UUID,
        *,
        actor_user_id: UUID,
        is_admin: bool = False,
        actor_role: str | DashboardRole | None = None,
        actor_scope: DataScope | str | None = None,
    ) -> TaskRecord | None:
        effective_admin = (
            str(actor_role) == DashboardRole.ADMIN.value
            if actor_role is not None
            else is_admin
        )
        required_owner_role = (
            str(actor_role)
            if actor_role is not None and not effective_admin
            else None
        )
        uow_role = (
            DashboardRole.ADMIN.value
            if effective_admin
            else (
                normalize_profile_role(str(actor_role)).value
                if actor_role is not None
                else None
            )
        )
        uow_scope = str(actor_scope) if actor_scope is not None else None
        db_role = getattr(self._db, "role", "api")
        async with _open_uow(
            self._db,
            actor_user_id=actor_user_id,
            actor_role=uow_role,
            actor_scope=uow_scope,
            is_worker=(db_role == "worker"),
        ) as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT * FROM {schema}.agent_tasks
                    WHERE task_id = %s AND (owner_user_id = %s OR %s)
                      AND (%s::text IS NULL OR owner_role = %s::text)
                    """,
                ),
                (
                    task_id,
                    actor_user_id,
                    effective_admin,
                    required_owner_role,
                    required_owner_role,
                ),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            record = _row_to_task_record(row)
            if not is_task_access_authorized(
                record,
                actor_user_id=actor_user_id,
                is_admin=is_admin,
                actor_role=actor_role,
                actor_scope=actor_scope,
            ):
                return None
            return record

    async def update_task(
        self,
        task_id: UUID,
        *,
        actor_user_id: UUID,
        is_admin: bool = False,
        actor_role: str | DashboardRole | None = None,
        actor_scope: DataScope | str | None = None,
        expected_status: TaskStatus | None = None,
        status: TaskStatus | None = None,
        plan: ExecutionPlan | None = None,
        result: AggregatedTaskResult | None = None,
        error: str | None = None,
    ) -> TaskRecord | None:
        effective_admin = (
            str(actor_role) == DashboardRole.ADMIN.value
            if actor_role is not None
            else is_admin
        )
        required_owner_role = (
            str(actor_role)
            if actor_role is not None and not effective_admin
            else None
        )
        uow_role = (
            DashboardRole.ADMIN.value
            if effective_admin
            else (
                normalize_profile_role(str(actor_role)).value
                if actor_role is not None
                else None
            )
        )
        uow_scope = str(actor_scope) if actor_scope is not None else None
        db_role = getattr(self._db, "role", "api")
        async with _open_uow(
            self._db,
            actor_user_id=actor_user_id,
            actor_role=uow_role,
            actor_scope=uow_scope,
            is_worker=(db_role == "worker"),
        ) as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT * FROM {schema}.agent_tasks
                    WHERE task_id = %s AND (owner_user_id = %s OR %s)
                      AND (%s::text IS NULL OR owner_role = %s::text)
                      AND (%s::text IS NULL OR status = %s::text)
                    FOR UPDATE
                    """,
                ),
                (
                    task_id,
                    actor_user_id,
                    effective_admin,
                    required_owner_role,
                    required_owner_role,
                    expected_status.value if expected_status is not None else None,
                    expected_status.value if expected_status is not None else None,
                ),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            existing_record = _row_to_task_record(row)
            if not is_task_access_authorized(
                existing_record,
                actor_user_id=actor_user_id,
                is_admin=is_admin,
                actor_role=actor_role,
                actor_scope=actor_scope,
            ):
                return None
            if status == TaskStatus.CANCELLED and str(row["status"]) in {
                TaskStatus.COMPLETED.value,
                TaskStatus.FAILED.value,
                TaskStatus.REJECTED.value,
            }:
                return None

            next_status = status.value if status is not None else str(row["status"])
            next_selected = (
                [a.value for a in plan.selected_agents]
                if plan is not None
                else (row.get("selected_agents") or [])
            )
            next_plan = (
                plan.model_dump(mode="json") if plan is not None else row.get("plan_json")
            )
            next_result = (
                result.model_dump(mode="json") if result is not None else row.get("result_json")
            )
            next_error = error if error is not None else row.get("error")
            now = datetime.now(UTC)

            upd = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    UPDATE {schema}.agent_tasks
                    SET status = %s,
                        selected_agents = %s,
                        plan_json = %s,
                        result_json = %s,
                        error = %s,
                        updated_at = %s
                    WHERE task_id = %s
                      AND (owner_user_id = %s OR %s)
                      AND (%s::text IS NULL OR owner_role = %s::text)
                      AND (%s::text IS NULL OR status = %s::text)
                    RETURNING *
                    """,
                ),
                (
                    next_status,
                    Jsonb(next_selected),
                    Jsonb(next_plan) if next_plan is not None else None,
                    Jsonb(next_result) if next_result is not None else None,
                    next_error,
                    now,
                    task_id,
                    actor_user_id,
                    effective_admin,
                    required_owner_role,
                    required_owner_role,
                    expected_status.value if expected_status is not None else None,
                    expected_status.value if expected_status is not None else None,
                ),
            )
            updated_row = await upd.fetchone()
            if updated_row is None:
                return None
            return _row_to_task_record(updated_row)

    async def claim_next_task(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 30,
    ) -> ClaimedTaskLease | None:
        """Atomically claim one eligible queued or lease-expired task with a fresh fencing token."""
        now = datetime.now(UTC)
        lease_expires = now + timedelta(seconds=lease_seconds)

        async with self._db.unit_of_work(is_worker=True) as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT s.task_id, s.attempts
                    FROM {schema}.task_execution_states s
                    WHERE s.status = 'queued'
                       OR (
                           s.status = 'running'
                           AND s.lease_expires_at IS NOT NULL
                           AND s.lease_expires_at <= %s
                       )
                       OR s.status = 'lease_expired'
                    ORDER BY s.updated_at ASC
                    FOR UPDATE OF s SKIP LOCKED
                    LIMIT 1
                    """,
                ),
                (now,),
            )
            claimed = await cur.fetchone()
            if claimed is None:
                return None

            task_id: UUID = claimed["task_id"]
            fencing_token = await uow.allocate_fencing_token()
            next_attempts = int(claimed["attempts"]) + 1

            await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    UPDATE {schema}.task_execution_states
                    SET status = 'running',
                        worker_id = %s,
                        fencing_token = %s,
                        attempts = %s,
                        lease_expires_at = %s,
                        updated_at = %s
                    WHERE task_id = %s
                    """,
                ),
                (worker_id, fencing_token, next_attempts, lease_expires, now, task_id),
            )
            await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    UPDATE {schema}.task_outbox
                    SET status = 'acknowledged',
                        acknowledged_at = COALESCE(acknowledged_at, %s)
                    WHERE task_id = %s AND status IN ('pending', 'published')
                    """,
                ),
                (now, task_id),
            )
            task_cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    UPDATE {schema}.agent_tasks
                    SET status = %s, updated_at = %s
                    WHERE task_id = %s
                    RETURNING *
                    """,
                ),
                (TaskStatus.RUNNING.value, now, task_id),
            )
            task_row = await task_cur.fetchone()
            assert task_row is not None
            return ClaimedTaskLease(
                task=_row_to_task_record(task_row),
                fencing_token=fencing_token,
                attempts=next_attempts,
                lease_expires_at=lease_expires,
            )

    async def complete_task_with_fencing(
        self,
        *,
        task_id: UUID,
        fencing_token: int,
        status: TaskStatus,
        result: AggregatedTaskResult | None = None,
        error: str | None = None,
    ) -> TaskRecord:
        """Persist final task outcome only if the caller holds the active fencing token."""
        if status not in {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
            raise InvalidStateTransitionError(
                f"Terminal task status expected, got '{status.value}'."
            )
        exec_state = (
            "completed"
            if status == TaskStatus.COMPLETED
            else ("cancelled" if status == TaskStatus.CANCELLED else "failed")
        )
        now = datetime.now(UTC)

        async with self._db.unit_of_work(is_worker=True) as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    UPDATE {schema}.task_execution_states
                    SET status = %s,
                        lease_expires_at = NULL,
                        updated_at = %s
                    WHERE task_id = %s
                      AND status = 'running'
                      AND fencing_token = %s
                    RETURNING task_id
                    """,
                ),
                (exec_state, now, task_id, fencing_token),
            )
            if await cur.fetchone() is None:
                raise StaleFencingTokenError(
                    f"Stale or inactive fencing_token={fencing_token} for task '{task_id}'."
                )

            task_cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    UPDATE {schema}.agent_tasks
                    SET status = %s,
                        result_json = COALESCE(%s, result_json),
                        error = %s,
                        updated_at = %s
                    WHERE task_id = %s
                    RETURNING *
                    """,
                ),
                (
                    status.value,
                    Jsonb(result.model_dump(mode="json")) if result is not None else None,
                    error,
                    now,
                    task_id,
                ),
            )
            row = await task_cur.fetchone()
            assert row is not None
            return _row_to_task_record(row)

    async def get_outbox_record(self, task_id: UUID) -> OutboxRecord | None:
        db_role = getattr(self._db, "role", "api")
        async with _open_uow(self._db, is_worker=(db_role == "worker")) as uow:
            cur = await uow.conn.execute(
                _q(self._db.schema, "SELECT * FROM {schema}.task_outbox WHERE task_id = %s"),
                (task_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            return OutboxRecord(
                outbox_id=row["outbox_id"],
                task_id=row["task_id"],
                status=str(row["status"]),
                attempts=int(row["attempts"]),
                next_retry_at=row["next_retry_at"],
                published_at=row.get("published_at"),
                acknowledged_at=row.get("acknowledged_at"),
            )

    async def reconcile_pending_outbox(self, *, limit: int = 20) -> list[OutboxRecord]:
        """Fetch due pending outbox entries under SKIP LOCKED for relay/sweep."""
        now = datetime.now(UTC)
        async with self._db.unit_of_work(is_worker=True) as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT * FROM {schema}.task_outbox
                    WHERE status = 'pending' AND next_retry_at <= %s
                    ORDER BY created_at ASC
                    FOR UPDATE SKIP LOCKED
                    LIMIT %s
                    """,
                ),
                (now, limit),
            )
            rows = await cur.fetchall()
            return [
                OutboxRecord(
                    outbox_id=r["outbox_id"],
                    task_id=r["task_id"],
                    status=str(r["status"]),
                    attempts=int(r["attempts"]),
                    next_retry_at=r["next_retry_at"],
                    published_at=r.get("published_at"),
                    acknowledged_at=r.get("acknowledged_at"),
                )
                for r in rows
            ]

    async def mark_outbox_published(self, outbox_id: UUID) -> None:
        now = datetime.now(UTC)
        async with self._db.unit_of_work(is_worker=True) as uow:
            await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    UPDATE {schema}.task_outbox
                    SET status = 'published', published_at = %s
                    WHERE outbox_id = %s AND status = 'pending'
                    """,
                ),
                (now, outbox_id),
            )

    async def record_outbox_failure(self, outbox_id: UUID, *, backoff_seconds: int = 5) -> str:
        """Increment outbox attempts and dead-letter after _MAX_OUTBOX_ATTEMPTS."""
        now = datetime.now(UTC)
        next_retry = now + timedelta(seconds=backoff_seconds)
        async with self._db.unit_of_work(is_worker=True) as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    UPDATE {schema}.task_outbox
                    SET attempts = attempts + 1,
                        status = CASE
                            WHEN attempts + 1 >= %s THEN 'dead_letter'
                            ELSE 'pending'
                        END,
                        next_retry_at = %s
                    WHERE outbox_id = %s
                    RETURNING status
                    """,
                ),
                (_MAX_OUTBOX_ATTEMPTS, next_retry, outbox_id),
            )
            row = await cur.fetchone()
            return str(row["status"]) if row is not None else "missing"


class PostgresApprovalRepository:
    """PostgreSQL ApprovalRepository with atomic SELECT FOR UPDATE & version checks."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    async def create(
        self, proposal: ActionProposal, approval_request: ApprovalRequest
    ) -> None:
        async with self._db.unit_of_work() as uow:
            try:
                await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        INSERT INTO {schema}.action_proposals (
                            action_id, task_id, source_agent, action_type, risk_tier,
                            target_resource_type, target_resource_id, proposed_parameters,
                            permitted_scope, requester_user_id, requester_role,
                            idempotency_key, payload_hash, proposal_json, is_mock,
                            created_at, expires_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                    ),
                    (
                        proposal.action_id,
                        proposal.task_id,
                        proposal.source_agent.value,
                        proposal.action_type.value,
                        proposal.risk_tier.value,
                        proposal.target_resource_type.value,
                        proposal.target_resource_id,
                        Jsonb(proposal.proposed_parameters),
                        proposal.permitted_scope.value,
                        proposal.requester_user_id,
                        proposal.requester_role.value,
                        proposal.idempotency_key,
                        proposal.payload_hash,
                        Jsonb(proposal.model_dump(mode="json")),
                        proposal.is_mock,
                        proposal.created_at,
                        proposal.expires_at,
                    ),
                )
                await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        INSERT INTO {schema}.approval_requests (
                            approval_id, action_id, task_id, requester_user_id,
                            approver_user_id, status, scope, payload_hash,
                            fencing_token, version, request_json,
                            requested_at, expires_at, decided_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, 1, %s, %s, %s, %s)
                        """,
                    ),
                    (
                        approval_request.approval_id,
                        approval_request.action_id,
                        proposal.task_id,
                        approval_request.requester_user_id,
                        approval_request.approver_user_id,
                        approval_request.status.value,
                        approval_request.scope.value,
                        approval_request.payload_hash,
                        Jsonb(approval_request.model_dump(mode="json")),
                        approval_request.requested_at,
                        approval_request.expires_at,
                        approval_request.approved_at or approval_request.rejected_at,
                    ),
                )
            except UniqueViolation as exc:
                raise ValueError(
                    f"Duplicate action_id or idempotency_key for '{proposal.action_id}'."
                ) from exc

    async def get_by_action_id(
        self, action_id: UUID
    ) -> tuple[ActionProposal, ApprovalRequest] | None:
        async with self._db.unit_of_work() as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT p.proposal_json, r.request_json
                    FROM {schema}.action_proposals p
                    JOIN {schema}.approval_requests r ON r.action_id = p.action_id
                    WHERE p.action_id = %s
                    """,
                ),
                (action_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            return (
                ActionProposal.model_validate(row["proposal_json"]),
                ApprovalRequest.model_validate(row["request_json"]),
            )

    async def get_by_idempotency_key(
        self, idempotency_key: str
    ) -> tuple[ActionProposal, ApprovalRequest] | None:
        async with self._db.unit_of_work() as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT p.proposal_json, r.request_json
                    FROM {schema}.action_proposals p
                    JOIN {schema}.approval_requests r ON r.action_id = p.action_id
                    WHERE p.idempotency_key = %s
                    """,
                ),
                (idempotency_key,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            return (
                ActionProposal.model_validate(row["proposal_json"]),
                ApprovalRequest.model_validate(row["request_json"]),
            )

    async def list_by_task_id(
        self, task_id: UUID
    ) -> list[tuple[ActionProposal, ApprovalRequest]]:
        async with self._db.unit_of_work() as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT p.proposal_json, r.request_json
                    FROM {schema}.action_proposals p
                    JOIN {schema}.approval_requests r ON r.action_id = p.action_id
                    WHERE p.task_id = %s
                    ORDER BY p.created_at ASC
                    """,
                ),
                (task_id,),
            )
            rows = await cur.fetchall()
            return [
                (
                    ActionProposal.model_validate(r["proposal_json"]),
                    ApprovalRequest.model_validate(r["request_json"]),
                )
                for r in rows
            ]

    async def update_approval(
        self, action_id: UUID, approval_request: ApprovalRequest
    ) -> None:
        async with self._db.unit_of_work() as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT approval_id, status, version, fencing_token
                    FROM {schema}.approval_requests
                    WHERE action_id = %s
                    FOR UPDATE
                    """,
                ),
                (action_id,),
            )
            existing = await cur.fetchone()
            if existing is None:
                raise KeyError(f"Approval request for '{action_id}' not found.")

            fencing_token = await uow.allocate_fencing_token()
            if fencing_token <= int(existing["fencing_token"]):
                raise StaleFencingTokenError("Allocated fencing token is not monotonic.")

            decided_at = approval_request.approved_at or approval_request.rejected_at
            upd = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    UPDATE {schema}.approval_requests
                    SET approver_user_id = %s,
                        status = %s,
                        fencing_token = %s,
                        version = version + 1,
                        request_json = %s,
                        decided_at = %s
                    WHERE action_id = %s
                      AND version = %s
                    """,
                ),
                (
                    approval_request.approver_user_id,
                    approval_request.status.value,
                    fencing_token,
                    Jsonb(approval_request.model_dump(mode="json")),
                    decided_at,
                    action_id,
                    int(existing["version"]),
                ),
            )
            if upd.rowcount != 1:
                raise InvalidStateTransitionError(
                    f"Concurrent modification detected for approval '{action_id}'."
                )

            if approval_request.approver_user_id is not None:
                await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        INSERT INTO {schema}.approval_decisions (
                            decision_id, approval_id, action_id, actor_user_id,
                            decision, expected_payload_hash, rejection_reason,
                            correlation_id, decided_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                    ),
                    (
                        uuid4(),
                        existing["approval_id"],
                        action_id,
                        approval_request.approver_user_id,
                        approval_request.status.value,
                        approval_request.payload_hash,
                        approval_request.rejection_reason,
                        approval_request.correlation_id,
                        decided_at or datetime.now(UTC),
                    ),
                )


class PostgresExecutionRepository:
    """PostgreSQL ExecutionRepository enforcing unique action_id/idempotency_key & fencing."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    async def save(self, outcome: ExecutionOutcome) -> None:
        async with self._db.unit_of_work() as uow:
            fencing_token = await uow.allocate_fencing_token()
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    INSERT INTO {schema}.action_executions (
                        execution_id, action_id, approval_id, action_type, status,
                        verification_status, idempotency_key, payload_hash,
                        fencing_token, execution_mode, is_mock, outcome_json,
                        started_at, completed_at, failure_reason
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (action_id) DO UPDATE SET
                        status = EXCLUDED.status,
                        verification_status = EXCLUDED.verification_status,
                        fencing_token = EXCLUDED.fencing_token,
                        outcome_json = EXCLUDED.outcome_json,
                        completed_at = EXCLUDED.completed_at,
                        failure_reason = EXCLUDED.failure_reason
                    WHERE {schema}.action_executions.fencing_token < EXCLUDED.fencing_token
                    RETURNING execution_id
                    """,
                ),
                (
                    outcome.execution_id,
                    outcome.action_id,
                    outcome.approval_id,
                    outcome.action_type.value,
                    outcome.status.value,
                    outcome.verification_status.value,
                    outcome.idempotency_key,
                    outcome.payload_hash,
                    fencing_token,
                    outcome.execution_mode.value,
                    outcome.is_mock,
                    Jsonb(outcome.model_dump(mode="json")),
                    outcome.started_at,
                    outcome.completed_at,
                    outcome.failure_reason,
                ),
            )
            if await cur.fetchone() is None:
                raise StaleFencingTokenError(
                    f"Execution write rejected due to stale fencing token for "
                    f"'{outcome.action_id}'."
                )

    async def get_by_action_id(self, action_id: UUID) -> ExecutionOutcome | None:
        async with self._db.unit_of_work() as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    "SELECT outcome_json FROM {schema}.action_executions WHERE action_id = %s",
                ),
                (action_id,),
            )
            row = await cur.fetchone()
            return ExecutionOutcome.model_validate(row["outcome_json"]) if row is not None else None

    async def get_by_idempotency_key(
        self, idempotency_key: str
    ) -> ExecutionOutcome | None:
        async with self._db.unit_of_work() as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT outcome_json FROM {schema}.action_executions
                    WHERE idempotency_key = %s
                    """,
                ),
                (idempotency_key,),
            )
            row = await cur.fetchone()
            return ExecutionOutcome.model_validate(row["outcome_json"]) if row is not None else None


class PostgresVerificationRepository:
    """PostgreSQL VerificationRepository preserving idempotency & conflict detection."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    async def save(self, record: VerificationRecord) -> None:
        async with self._db.unit_of_work() as uow:
            ins = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    INSERT INTO {schema}.verification_records (
                        verification_id, execution_id, action_id, idempotency_key,
                        payload_hash, verification_status, result_json, checked_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (execution_id) DO NOTHING
                    RETURNING verification_id
                    """,
                ),
                (
                    record.verification_id,
                    record.execution_id,
                    record.action_id,
                    record.idempotency_key,
                    record.payload_hash,
                    record.result.verification_status.value,
                    Jsonb(record.result.model_dump(mode="json")),
                    record.result.checked_at,
                ),
            )
            if await ins.fetchone() is not None:
                return

            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT action_id, payload_hash, verification_status
                    FROM {schema}.verification_records
                    WHERE execution_id = %s
                    """,
                ),
                (record.execution_id,),
            )
            existing = await cur.fetchone()
            if (
                existing is not None
                and existing["action_id"] == record.action_id
                and str(existing["payload_hash"]) == record.payload_hash
                and str(existing["verification_status"])
                == record.result.verification_status.value
            ):
                return
            raise ValueError(
                f"Conflicting verification record for execution_id '{record.execution_id}'."
            )

    async def get_by_execution_id(self, execution_id: UUID) -> VerificationRecord | None:
        async with self._db.unit_of_work() as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    "SELECT * FROM {schema}.verification_records WHERE execution_id = %s",
                ),
                (execution_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            return VerificationRecord(
                verification_id=row["verification_id"],
                action_id=row["action_id"],
                execution_id=row["execution_id"],
                idempotency_key=str(row["idempotency_key"]),
                payload_hash=str(row["payload_hash"]),
                result=json.loads(json.dumps(row["result_json"])),
            )


class PostgresAuditRepository:
    """Append-only PostgreSQL AuditRepository backed by <schema>.audit_logs."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    async def append_event(self, event: AuditEvent) -> None:
        normalized_role: str | None = None
        if event.canonical_role:
            try:
                normalized_role = normalize_profile_role(event.canonical_role).value
            except ValueError:
                normalized_role = None
        db_role = getattr(self._db, "role", "api")
        async with _open_uow(
            self._db,
            actor_user_id=event.user_id,
            actor_role=normalized_role,
            is_worker=(db_role == "worker"),
        ) as uow:
            await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    INSERT INTO {schema}.audit_logs (
                        event_id, request_id, event_type, access_decision, reason_code,
                        user_id, canonical_role, requesting_agent, requested_tool,
                        metadata_json, created_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                ),
                (
                    event.event_id,
                    event.request_id,
                    event.event_type,
                    event.access_decision,
                    event.reason_code,
                    event.user_id,
                    event.canonical_role,
                    event.requesting_agent,
                    event.requested_tool,
                    Jsonb(event.metadata),
                    event.timestamp,
                ),
            )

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
        task_id_str = str(task_id) if task_id is not None else None
        event_type_str = event_type.value if event_type is not None else None
        safe_offset = max(0, offset)
        safe_limit = max(0, limit)
        sql_template = (
            """
            SELECT * FROM {schema}.audit_logs
            WHERE (%s::uuid IS NULL OR user_id = %s::uuid)
              AND (%s::text IS NULL OR event_type = %s::text)
              AND (%s::text IS NULL OR metadata_json->>'task_id' = %s::text)
            ORDER BY created_at ASC
            LIMIT %s OFFSET %s
            """
            if ascending
            else """
            SELECT * FROM {schema}.audit_logs
            WHERE (%s::uuid IS NULL OR user_id = %s::uuid)
              AND (%s::text IS NULL OR event_type = %s::text)
              AND (%s::text IS NULL OR metadata_json->>'task_id' = %s::text)
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s
            """
        )
        db_role = getattr(self._db, "role", "api")
        async with _open_uow(
            self._db,
            actor_user_id=user_id,
            actor_role=(DashboardRole.ADMIN.value if db_role == "api" else None),
            is_worker=(db_role == "worker"),
        ) as uow:
            cur = await uow.conn.execute(
                _q(self._db.schema, sql_template),
                (
                    user_id,
                    user_id,
                    event_type_str,
                    event_type_str,
                    task_id_str,
                    task_id_str,
                    safe_limit,
                    safe_offset,
                ),
            )
            rows = await cur.fetchall()
            return [
                AuditEvent(
                    event_id=r["event_id"],
                    request_id=str(r["request_id"]),
                    event_type=str(r["event_type"]),
                    access_decision=r["access_decision"],
                    reason_code=str(r["reason_code"]),
                    user_id=r.get("user_id"),
                    canonical_role=r.get("canonical_role"),
                    requesting_agent=r.get("requesting_agent"),
                    requested_tool=r.get("requested_tool"),
                    metadata=dict(r.get("metadata_json") or {}),
                    timestamp=r["created_at"],
                )
                for r in rows
            ]
