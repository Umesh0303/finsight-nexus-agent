"""Controlled parallel & sequential sub-agent execution manager."""

import asyncio
import time
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from src.agents.interfaces import SubAgentAdapter
from src.agents.nexus.schemas import (
    ExecutionPlan,
    ExecutionStrategy,
    SubAgentResponse,
    SubAgentTaskInput,
)
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.orchestration.protocol import (
    AgentRequestEnvelope,
    AgentResponseEnvelope,
    sanitize_shared_context,
)
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName
from src.tools.gateway import bind_active_task_id, reset_active_task_id


class RetryableAgentError(RuntimeError):
    """Transient sub-agent error eligible for bounded retry."""


class ExecutionManager:
    """Executes permitted sub-agent tasks with concurrency, timeout, retry, and idempotency."""

    def __init__(
        self,
        *,
        adapters: dict[AgentName, SubAgentAdapter],
        audit_service: AuditService | None = None,
        max_concurrency: int = 3,
        timeout_seconds: float = 5.0,
        max_retries: int = 1,
        max_cached_results: int = 1000,
    ) -> None:
        self._adapters = adapters
        self._audit = audit_service
        self._max_concurrency = max(1, max_concurrency)
        self._timeout_seconds = timeout_seconds
        self._max_retries = max(0, max_retries)
        self._max_cached_results = max(1, max_cached_results)
        self._state_lock = asyncio.Lock()
        self._in_flight: dict[tuple[UUID, AgentName], asyncio.Task[SubAgentResponse]] = {}
        self._completed_results: OrderedDict[tuple[UUID, AgentName], SubAgentResponse] = (
            OrderedDict()
        )

    async def execute_plan(
        self,
        *,
        plan: ExecutionPlan,
        authorized_contexts: dict[AgentName, AgentExecutionContext],
    ) -> list[SubAgentResponse]:
        """Run sub-tasks sequentially or in parallel according to the ExecutionPlan."""
        if not plan.sub_tasks or plan.execution_strategy == ExecutionStrategy.NONE:
            return []

        if plan.execution_strategy == ExecutionStrategy.SEQUENTIAL:
            return await self._execute_sequential(plan.sub_tasks, authorized_contexts)

        return await self._execute_parallel(plan.sub_tasks, authorized_contexts)

    async def _execute_sequential(
        self,
        sub_tasks: list[SubAgentTaskInput],
        authorized_contexts: dict[AgentName, AgentExecutionContext],
    ) -> list[SubAgentResponse]:
        responses: list[SubAgentResponse] = []
        upstream_by_agent: dict[str, dict[str, Any]] = {}

        for task in sub_tasks:
            enriched_context = {
                dep.value: upstream_by_agent[dep.value]
                for dep in task.depends_on
                if dep.value in upstream_by_agent
            }
            enriched_task = (
                task.model_copy(update={"upstream_context": enriched_context})
                if enriched_context
                else task
            )
            resp = await self._execute_single(enriched_task, authorized_contexts)
            responses.append(resp)
            upstream_by_agent[resp.agent_name.value] = sanitize_shared_context(
                {
                    "execution_status": resp.execution_status,
                    "findings": resp.findings,
                    "confidence": resp.confidence,
                }
            )
        return responses

    async def _execute_parallel(
        self,
        sub_tasks: list[SubAgentTaskInput],
        authorized_contexts: dict[AgentName, AgentExecutionContext],
    ) -> list[SubAgentResponse]:
        semaphore = asyncio.Semaphore(self._max_concurrency)

        async def _guarded(task: SubAgentTaskInput) -> SubAgentResponse:
            async with semaphore:
                return await self._execute_single(task, authorized_contexts)

        tasks = [asyncio.create_task(_guarded(t)) for t in sub_tasks]
        try:
            results = await asyncio.gather(*tasks)
            return list(results)
        except BaseException:
            for t in tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    async def dispatch_envelope(
        self,
        *,
        envelope: AgentRequestEnvelope,
        authorized_contexts: dict[AgentName, AgentExecutionContext],
    ) -> AgentResponseEnvelope:
        """Execute a validated AgentRequestEnvelope with deadline & scope enforcement."""
        if envelope.permitted_scope != envelope.identity.authorized_scope:
            return AgentResponseEnvelope(
                request_id=envelope.request_id,
                task_id=envelope.task_id,
                correlation_id=envelope.correlation_id,
                agent_name=envelope.target_agent,
                execution_status="failed",
                limitations=["Envelope permitted_scope does not match identity.authorized_scope."],
                error="scope_mismatch",
                period_label=envelope.analysis_period_label,
            )

        remaining_timeout: float | None = None
        if envelope.deadline_utc is not None:
            deadline = (
                envelope.deadline_utc.replace(tzinfo=UTC)
                if envelope.deadline_utc.tzinfo is None
                else envelope.deadline_utc.astimezone(UTC)
            )
            remaining_timeout = (deadline - datetime.now(UTC)).total_seconds()
            if remaining_timeout <= 0:
                return AgentResponseEnvelope(
                    request_id=envelope.request_id,
                    task_id=envelope.task_id,
                    correlation_id=envelope.correlation_id,
                    agent_name=envelope.target_agent,
                    execution_status="timeout",
                    limitations=["Request deadline_utc expired before agent dispatch."],
                    error="deadline_expired",
                    period_label=envelope.analysis_period_label,
                )

        task = SubAgentTaskInput(
            task_id=envelope.task_id,
            target_agent=envelope.target_agent,
            objective=envelope.intent,
            upstream_context=sanitize_shared_context(envelope.approved_context_refs),
            identity=envelope.identity,
        )
        try:
            coro = self._execute_single(task, authorized_contexts)
            raw_resp = (
                await asyncio.wait_for(coro, timeout=min(self._timeout_seconds, remaining_timeout))
                if remaining_timeout is not None
                else await coro
            )
        except TimeoutError:
            return AgentResponseEnvelope(
                request_id=envelope.request_id,
                task_id=envelope.task_id,
                correlation_id=envelope.correlation_id,
                agent_name=envelope.target_agent,
                execution_status="timeout",
                limitations=["Request exceeded envelope deadline_utc during execution."],
                error="deadline_expired",
                period_label=envelope.analysis_period_label,
            )

        return AgentResponseEnvelope(
            request_id=envelope.request_id,
            task_id=envelope.task_id,
            correlation_id=envelope.correlation_id,
            agent_name=raw_resp.agent_name,
            execution_status=raw_resp.execution_status,
            findings=raw_resp.findings,
            metrics=dict(raw_resp.metrics),
            evidence_references=raw_resp.evidence_references,
            recommendations=raw_resp.recommendations,
            data_source="synthetic_fixture" if raw_resp.is_mock else "supabase_rls",
            is_mock=raw_resp.is_mock,
            confidence=raw_resp.confidence,
            limitations=raw_resp.limitations,
            period_label=envelope.analysis_period_label,
        )

    async def _execute_single(
        self,
        task: SubAgentTaskInput,
        authorized_contexts: dict[AgentName, AgentExecutionContext],
    ) -> SubAgentResponse:
        agent_ctx = authorized_contexts.get(task.target_agent)
        adapter = self._adapters.get(task.target_agent)
        if agent_ctx is None or adapter is None:
            return SubAgentResponse(
                agent_name=task.target_agent,
                execution_status="failed",
                limitations=[
                    f"Agent '{task.target_agent.value}' is not authorized or has no adapter."
                ],
                is_mock=True,
            )

        # Defense-in-depth: ensure trusted AgentExecutionContext matches target agent
        if agent_ctx.agent != task.target_agent:
            return SubAgentResponse(
                agent_name=task.target_agent,
                execution_status="failed",
                limitations=[f"Agent context mismatch for '{task.target_agent.value}'."],
                is_mock=True,
            )

        dedup_key = (task.task_id, task.target_agent)
        is_owner = False

        async with self._state_lock:
            if dedup_key in self._completed_results:
                self._completed_results.move_to_end(dedup_key)
                return SubAgentResponse(
                    agent_name=task.target_agent,
                    execution_status="failed",
                    limitations=[
                        (
                            f"Duplicate execution prevented for "
                            f"({task.task_id}, {task.target_agent.value})."
                        )
                    ],
                    is_mock=True,
                )

            in_flight_task = self._in_flight.get(dedup_key)
            if in_flight_task is None:
                in_flight_task = asyncio.create_task(
                    self._run_with_retries(task, agent_ctx, adapter)
                )
                self._in_flight[dedup_key] = in_flight_task
                is_owner = True

        if not is_owner:
            # Share the in-flight execution result without invoking the adapter twice
            return await asyncio.shield(in_flight_task)

        try:
            result = await in_flight_task
        except asyncio.CancelledError:
            async with self._state_lock:
                self._in_flight.pop(dedup_key, None)
            raise
        except Exception:
            async with self._state_lock:
                self._in_flight.pop(dedup_key, None)
            raise

        async with self._state_lock:
            self._in_flight.pop(dedup_key, None)
            self._completed_results[dedup_key] = result
            if len(self._completed_results) > self._max_cached_results:
                self._completed_results.popitem(last=False)
        return result

    async def _record_agent_event(
        self,
        *,
        task: SubAgentTaskInput,
        event_type: AuditEventType,
        access_decision: Literal["ALLOW", "DENY", "INFO"],
        execution_status: str,
        reason_code: str,
        successful_tool_count: int = 0,
        failed_tool_count: int = 0,
    ) -> None:
        if self._audit is None or task.identity is None:
            return
        await self._audit.record(
            request_id=task.identity.request_id,
            event_type=event_type,
            access_decision=access_decision,
            reason_code=reason_code,
            user_id=task.identity.user_id,
            canonical_role=task.identity.role.value,
            requesting_agent=task.target_agent.value,
            metadata={
                "task_id": str(task.task_id),
                "agent_name": task.target_agent.value,
                "execution_status": execution_status,
                "successful_tool_count": successful_tool_count,
                "failed_tool_count": failed_tool_count,
            },
        )

    async def _run_with_retries(
        self,
        task: SubAgentTaskInput,
        agent_ctx: AgentExecutionContext,
        adapter: SubAgentAdapter,
    ) -> SubAgentResponse:
        start = time.perf_counter()
        last_error: str | None = None
        attempts = self._max_retries + 1

        await self._record_agent_event(
            task=task,
            event_type=AuditEventType.AGENT_STARTED,
            access_decision="ALLOW",
            execution_status="running",
            reason_code="agent_started",
        )
        task_token = bind_active_task_id(task.task_id)
        try:
            for attempt in range(attempts):
                try:
                    resp = await asyncio.wait_for(
                        adapter.execute(task, agent_ctx),
                        timeout=self._timeout_seconds,
                    )
                    ev_type: AuditEventType
                    decision: Literal["ALLOW", "DENY", "INFO"]
                    if resp.execution_status == "skipped":
                        ev_type = AuditEventType.AGENT_SKIPPED
                        decision = "INFO"
                    elif resp.execution_status == "blocked":
                        ev_type = AuditEventType.AGENT_BLOCKED
                        decision = "DENY"
                    elif resp.execution_status in {"success", "partial"}:
                        ev_type = AuditEventType.AGENT_COMPLETED
                        decision = "ALLOW"
                    else:
                        ev_type = AuditEventType.AGENT_FAILED
                        decision = "INFO"
                    await self._record_agent_event(
                        task=task,
                        event_type=ev_type,
                        access_decision=decision,
                        execution_status=resp.execution_status,
                        reason_code=resp.skip_or_block_reason or f"agent_{resp.execution_status}",
                        successful_tool_count=resp.successful_tool_count,
                        failed_tool_count=resp.failed_tool_count,
                    )
                    return resp
                except TimeoutError:
                    duration_ms = round((time.perf_counter() - start) * 1000, 3)
                    await self._record_agent_event(
                        task=task,
                        event_type=AuditEventType.AGENT_FAILED,
                        access_decision="INFO",
                        execution_status="timeout",
                        reason_code="agent_timeout",
                    )
                    return SubAgentResponse(
                        agent_name=task.target_agent,
                        execution_status="timeout",
                        limitations=[
                            f"Agent '{task.target_agent.value}' timed out after "
                            f"{self._timeout_seconds}s."
                        ],
                        execution_duration_ms=duration_ms,
                        is_mock=True,
                    )
                except asyncio.CancelledError:
                    # Never swallow or retry cancellation; propagate to halt workflow
                    raise
                except RetryableAgentError as exc:
                    last_error = str(exc)
                    if attempt + 1 < attempts:
                        await asyncio.sleep(0.01)
                        continue
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    break
        finally:
            reset_active_task_id(task_token)

        duration_ms = round((time.perf_counter() - start) * 1000, 3)
        await self._record_agent_event(
            task=task,
            event_type=AuditEventType.AGENT_FAILED,
            access_decision="INFO",
            execution_status="failed",
            reason_code="agent_execution_failed",
        )
        return SubAgentResponse(
            agent_name=task.target_agent,
            execution_status="failed",
            limitations=[
                f"Agent '{task.target_agent.value}' failed: {last_error or 'unknown error'}."
            ],
            execution_duration_ms=duration_ms,
            is_mock=True,
        )
