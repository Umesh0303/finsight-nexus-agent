"""Structured task planner for NEXUS."""

from uuid import UUID

from src.agents.nexus.schemas import (
    ExecutionPlan,
    ExecutionStrategy,
    IntentCategory,
    SubAgentTaskInput,
)
from src.identity.models import IdentityContext
from src.schemas.tasks import AgentName, TaskStatus


class TaskPlanner:
    """Builds a structured ExecutionPlan without bypassing role authorization."""

    def build_plan(
        self,
        *,
        task_id: UUID,
        identity: IdentityContext,
        query: str,
        intent: IntentCategory,
        candidate_agents: list[AgentName],
        customer_id: str | UUID | None = None,
    ) -> ExecutionPlan:
        """Create an ExecutionPlan with strategy and dependency metadata."""
        if not candidate_agents:
            return ExecutionPlan(
                task_id=task_id,
                user_id=identity.user_id,
                dashboard_role=identity.role,
                intent=intent,
                candidate_agents=[],
                selected_agents=[],
                execution_strategy=ExecutionStrategy.NONE,
                required_permissions=[],
                sub_tasks=[],
                status=TaskStatus.PLANNING,
                metadata={"query_length": len(query)},
            )

        # Sequential when both SHERLOCK and FINN are involved for investigation context,
        # otherwise parallel for independent multi-agent tasks.
        if (
            AgentName.SHERLOCK in candidate_agents
            and AgentName.FINN in candidate_agents
            and len(candidate_agents) == 2
        ):
            strategy = ExecutionStrategy.SEQUENTIAL
            ordered_agents = [AgentName.FINN, AgentName.SHERLOCK]
        elif len(candidate_agents) > 1:
            strategy = ExecutionStrategy.PARALLEL
            ordered_agents = list(candidate_agents)
        else:
            strategy = ExecutionStrategy.SINGLE
            ordered_agents = list(candidate_agents)

        sub_tasks: list[SubAgentTaskInput] = []
        for idx, agent in enumerate(ordered_agents):
            depends_on = (
                [ordered_agents[idx - 1]]
                if strategy == ExecutionStrategy.SEQUENTIAL and idx > 0
                else []
            )
            sub_tasks.append(
                SubAgentTaskInput(
                    task_id=task_id,
                    target_agent=agent,
                    objective=query,
                    customer_id=customer_id,
                    depends_on=depends_on,
                )
            )

        return ExecutionPlan(
            task_id=task_id,
            user_id=identity.user_id,
            dashboard_role=identity.role,
            intent=intent,
            candidate_agents=ordered_agents,
            selected_agents=[],
            execution_strategy=strategy,
            required_permissions=[f"invoke:{a.value}" for a in ordered_agents],
            sub_tasks=sub_tasks,
            status=TaskStatus.PLANNING,
            metadata={"scope": identity.authorized_scope.value},
        )
