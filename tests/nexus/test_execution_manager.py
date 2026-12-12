"""Tests for ExecutionManager: parallel, sequential, concurrency, timeout, retry, cancel."""

import asyncio
from uuid import uuid4

from src.agents.nexus.schemas import (
    ExecutionPlan,
    ExecutionStrategy,
    IntentCategory,
    SubAgentResponse,
    SubAgentTaskInput,
)
from src.identity.models import DashboardRole, DataScope
from src.orchestration.execution_manager import ExecutionManager, RetryableAgentError
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName


def _ctx(agent: AgentName) -> AgentExecutionContext:
    return AgentExecutionContext(
        agent=agent,
        effective_scope=DataScope.ADMIN_SCOPE,
        issued_by="nexus_orchestrator",
    )


async def test_sequential_execution_passes_upstream_context() -> None:
    seen_upstream: dict[AgentName, dict[str, object]] = {}

    class _SeqAdapter:
        def __init__(self, name: AgentName) -> None:
            self._name = name

        @property
        def agent_name(self) -> str:
            return self._name.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            _ = agent_ctx
            seen_upstream[self._name] = dict(task.upstream_context)
            return SubAgentResponse(
                agent_name=self._name,
                execution_status="success",
                findings=[f"{self._name.value} ok"],
                evidence_references=[f"mock://{self._name.value}/1"],
                confidence=0.8,
            )

    task_id = uuid4()
    plan = ExecutionPlan(
        task_id=task_id,
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.MULTI_DOMAIN,
        candidate_agents=[AgentName.FINN, AgentName.SHERLOCK],
        selected_agents=[AgentName.FINN, AgentName.SHERLOCK],
        execution_strategy=ExecutionStrategy.SEQUENTIAL,
        sub_tasks=[
            SubAgentTaskInput(task_id=task_id, target_agent=AgentName.FINN, objective="q"),
            SubAgentTaskInput(
                task_id=task_id,
                target_agent=AgentName.SHERLOCK,
                objective="q",
                depends_on=[AgentName.FINN],
            ),
        ],
    )
    mgr = ExecutionManager(
        adapters={
            AgentName.FINN: _SeqAdapter(AgentName.FINN),
            AgentName.SHERLOCK: _SeqAdapter(AgentName.SHERLOCK),
        }
    )
    responses = await mgr.execute_plan(
        plan=plan,
        authorized_contexts={
            AgentName.FINN: _ctx(AgentName.FINN),
            AgentName.SHERLOCK: _ctx(AgentName.SHERLOCK),
        },
    )
    assert len(responses) == 2
    assert seen_upstream[AgentName.FINN] == {}
    assert "finn" in seen_upstream[AgentName.SHERLOCK]


async def test_parallel_execution_enforces_concurrency_limit() -> None:
    active = 0
    max_seen = 0

    class _SlowAdapter:
        def __init__(self, name: AgentName) -> None:
            self._name = name

        @property
        def agent_name(self) -> str:
            return self._name.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            nonlocal active, max_seen
            _ = (task, agent_ctx)
            active += 1
            max_seen = max(max_seen, active)
            await asyncio.sleep(0.03)
            active -= 1
            return SubAgentResponse(
                agent_name=self._name,
                execution_status="success",
                findings=["ok"],
                evidence_references=["mock://1"],
                confidence=0.9,
            )

    task_id = uuid4()
    agents = [AgentName.FINN, AgentName.SHERLOCK, AgentName.ATLAS]
    plan = ExecutionPlan(
        task_id=task_id,
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.MULTI_DOMAIN,
        candidate_agents=agents,
        selected_agents=agents,
        execution_strategy=ExecutionStrategy.PARALLEL,
        sub_tasks=[
            SubAgentTaskInput(task_id=task_id, target_agent=a, objective="q") for a in agents
        ],
    )
    mgr = ExecutionManager(
        adapters={a: _SlowAdapter(a) for a in agents},
        max_concurrency=2,
    )
    responses = await mgr.execute_plan(
        plan=plan,
        authorized_contexts={a: _ctx(a) for a in agents},
    )
    assert len(responses) == 3
    assert max_seen <= 2


async def test_timeout_failure_and_partial_success() -> None:
    class _TimeoutAdapter:
        @property
        def agent_name(self) -> str:
            return AgentName.SHERLOCK.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            _ = (task, agent_ctx)
            await asyncio.sleep(0.5)
            return SubAgentResponse(agent_name=AgentName.SHERLOCK, execution_status="success")

    class _OkAdapter:
        @property
        def agent_name(self) -> str:
            return AgentName.FINN.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            _ = (task, agent_ctx)
            return SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="success",
                findings=["ok"],
                evidence_references=["mock://finn/1"],
                confidence=0.85,
            )

    task_id = uuid4()
    plan = ExecutionPlan(
        task_id=task_id,
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.MULTI_DOMAIN,
        candidate_agents=[AgentName.FINN, AgentName.SHERLOCK],
        selected_agents=[AgentName.FINN, AgentName.SHERLOCK],
        execution_strategy=ExecutionStrategy.PARALLEL,
        sub_tasks=[
            SubAgentTaskInput(task_id=task_id, target_agent=AgentName.FINN, objective="q"),
            SubAgentTaskInput(task_id=task_id, target_agent=AgentName.SHERLOCK, objective="q"),
        ],
    )
    mgr = ExecutionManager(
        adapters={AgentName.FINN: _OkAdapter(), AgentName.SHERLOCK: _TimeoutAdapter()},
        timeout_seconds=0.05,
    )
    responses = await mgr.execute_plan(
        plan=plan,
        authorized_contexts={
            AgentName.FINN: _ctx(AgentName.FINN),
            AgentName.SHERLOCK: _ctx(AgentName.SHERLOCK),
        },
    )
    by_name = {r.agent_name: r for r in responses}
    assert by_name[AgentName.FINN].execution_status == "success"
    assert by_name[AgentName.SHERLOCK].execution_status == "timeout"


async def test_bounded_retry_recovers_transient_error_and_prevents_duplicates() -> None:
    attempts = 0

    class _FlakyAdapter:
        @property
        def agent_name(self) -> str:
            return AgentName.FINN.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            nonlocal attempts
            _ = (task, agent_ctx)
            attempts += 1
            if attempts == 1:
                raise RetryableAgentError("Transient glitch")
            return SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="success",
                findings=["recovered"],
                evidence_references=["mock://finn/1"],
                confidence=0.8,
            )

    task_id = uuid4()
    plan = ExecutionPlan(
        task_id=task_id,
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.FINANCIAL_INTELLIGENCE,
        candidate_agents=[AgentName.FINN],
        selected_agents=[AgentName.FINN],
        execution_strategy=ExecutionStrategy.SINGLE,
        sub_tasks=[SubAgentTaskInput(task_id=task_id, target_agent=AgentName.FINN, objective="q")],
    )
    mgr = ExecutionManager(adapters={AgentName.FINN: _FlakyAdapter()}, max_retries=1)
    ctx_map = {AgentName.FINN: _ctx(AgentName.FINN)}

    first = await mgr.execute_plan(plan=plan, authorized_contexts=ctx_map)
    assert first[0].execution_status == "success"
    assert attempts == 2

    # Second execution with same (task_id, agent_name) is blocked as duplicate
    second = await mgr.execute_plan(plan=plan, authorized_contexts=ctx_map)
    assert second[0].execution_status == "failed"
    assert "Duplicate execution prevented" in second[0].limitations[0]
