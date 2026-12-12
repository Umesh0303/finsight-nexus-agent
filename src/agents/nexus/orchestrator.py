"""NEXUS Autonomous Orchestrator service wrapper."""

from typing import Any
from uuid import UUID

from src.agents.atlas.agent import AtlasAgent
from src.agents.finn.agent import FinnAgent
from src.agents.interfaces import SubAgentAdapter
from src.agents.nexus.classifier import IntentClassifier
from src.agents.nexus.planner import TaskPlanner
from src.agents.nexus.router import AgentRouter
from src.agents.nexus.schemas import AggregatedTaskResult, ExecutionPlan
from src.agents.sherlock.agent import SherlockAgent
from src.api.exceptions import AuthorizationError
from src.identity.models import IdentityContext
from src.orchestration.execution_manager import ExecutionManager
from src.orchestration.graph import build_nexus_graph
from src.orchestration.state import NexusGraphState
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName, TaskStatus
from src.validation.aggregator import ResultAggregator


class NexusOrchestrator:
    """Coordinates intent classification, permission-checked routing, and LangGraph execution."""

    def __init__(
        self,
        *,
        permission_engine: PermissionEngine,
        adapters: dict[AgentName, SubAgentAdapter] | None = None,
        max_concurrency: int = 3,
        timeout_seconds: float = 5.0,
        max_retries: int = 1,
    ) -> None:
        self._classifier = IntentClassifier()
        self._planner = TaskPlanner()
        self._router = AgentRouter(permission_engine)
        resolved_adapters: dict[AgentName, SubAgentAdapter] = adapters or {
            AgentName.FINN: FinnAgent(permission_engine=permission_engine),
            AgentName.SHERLOCK: SherlockAgent(permission_engine=permission_engine),
            AgentName.ATLAS: AtlasAgent(permission_engine=permission_engine),
        }
        self._execution_manager = ExecutionManager(
            adapters=resolved_adapters,
            max_concurrency=max_concurrency,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )
        self._aggregator = ResultAggregator()
        self._graph = build_nexus_graph(
            classifier=self._classifier,
            planner=self._planner,
            router=self._router,
            execution_manager=self._execution_manager,
            aggregator=self._aggregator,
        )

    async def run_task(
        self,
        *,
        task_id: UUID,
        identity: IdentityContext,
        query: str,
        customer_id: UUID | None = None,
    ) -> tuple[TaskStatus, ExecutionPlan | None, AggregatedTaskResult | None, str | None]:
        """Execute the NEXUS LangGraph workflow for an authenticated task."""
        initial_state: NexusGraphState = {
            "task_id": task_id,
            "identity": identity,
            "query": query,
            "customer_id": customer_id,
            "cancelled": False,
        }
        config: dict[str, Any] = {"configurable": {"thread_id": str(task_id)}}
        final_state: dict[str, Any] = await self._graph.ainvoke(initial_state, config=config)

        status: TaskStatus = final_state.get("status", TaskStatus.FAILED)
        plan: ExecutionPlan | None = final_state.get("plan")
        result: AggregatedTaskResult | None = final_state.get("aggregated_result")
        error: str | None = final_state.get("error")

        if status == TaskStatus.FAILED and error and "not authorized" in error.lower():
            raise AuthorizationError(error, error_code="agent_not_permitted")

        return status, plan, result, error
