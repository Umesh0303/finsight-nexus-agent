"""Permission-aware agent router reusing Phase 2 PermissionEngine."""

from src.agents.nexus.schemas import ExecutionPlan, ExecutionStrategy
from src.api.exceptions import AuthorizationError
from src.identity.models import DashboardRole, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName


class AgentRouter:
    """Validates NEXUS and candidate sub-agents via Phase 2 PermissionEngine."""

    def __init__(self, permission_engine: PermissionEngine) -> None:
        self._permission_engine = permission_engine

    async def authorize_plan(
        self,
        *,
        identity: IdentityContext,
        plan: ExecutionPlan,
    ) -> tuple[ExecutionPlan, dict[AgentName, AgentExecutionContext]]:
        """Authorize NEXUS first, then filter candidate sub-agents by caller role."""
        # Always authorize NEXUS itself (blocks customer/unassigned fail-closed)
        await self._permission_engine.authorize_agent(
            identity=identity,
            agent=AgentName.NEXUS,
            issued_by="api_gateway",
        )

        authorized_contexts: dict[AgentName, AgentExecutionContext] = {}
        selected: list[AgentName] = []
        denied: list[AgentName] = []

        for agent in plan.candidate_agents:
            try:
                ctx = await self._permission_engine.authorize_agent(
                    identity=identity,
                    agent=agent,
                    issued_by="nexus_orchestrator",
                )
                authorized_contexts[agent] = ctx
                selected.append(agent)
            except AuthorizationError:
                denied.append(agent)

        filtered_tasks = [
            task for task in plan.sub_tasks if task.target_agent in authorized_contexts
        ]
        # Clean up depends_on if an upstream agent was denied by role policy,
        # and propagate server-resolved customer scope for RISK_ANALYST -> SHERLOCK.
        cleaned_tasks = [
            task.model_copy(
                update={
                    "depends_on": [dep for dep in task.depends_on if dep in authorized_contexts],
                    "scoped_customer_ids": (
                        (task.customer_id,)
                        if (
                            identity.role == DashboardRole.RISK_ANALYST
                            and task.target_agent == AgentName.SHERLOCK
                            and task.customer_id is not None
                            and task.scoped_customer_ids is None
                        )
                        else task.scoped_customer_ids
                    ),
                }
            )
            for task in filtered_tasks
        ]

        strategy = plan.execution_strategy
        if not selected:
            strategy = ExecutionStrategy.NONE
        elif len(selected) == 1:
            strategy = ExecutionStrategy.SINGLE

        updated_plan = plan.model_copy(
            update={
                "selected_agents": selected,
                "denied_agents": denied,
                "sub_tasks": cleaned_tasks,
                "execution_strategy": strategy,
            }
        )
        return updated_plan, authorized_contexts
