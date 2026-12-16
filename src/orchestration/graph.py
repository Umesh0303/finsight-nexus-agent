"""LangGraph StateGraph construction for NEXUS Autonomous Orchestrator."""

from datetime import UTC, datetime
from typing import Any, Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from src.agents.nexus.classifier import IntentClassifier
from src.agents.nexus.planner import TaskPlanner
from src.agents.nexus.router import AgentRouter
from src.api.exceptions import AuthorizationError
from src.orchestration.execution_manager import ExecutionManager
from src.orchestration.state import NexusGraphState
from src.schemas.tasks import TaskStatus
from src.validation.aggregator import ResultAggregator


def build_nexus_graph(
    *,
    classifier: IntentClassifier,
    planner: TaskPlanner,
    router: AgentRouter,
    execution_manager: ExecutionManager,
    aggregator: ResultAggregator,
    checkpointer: Any | None = None,
) -> Any:
    """Build and compile the NEXUS LangGraph StateGraph."""

    async def initialize_task(state: NexusGraphState) -> dict[str, Any]:
        started_at = datetime.now(UTC)
        if state.get("cancelled"):
            return {
                "status": TaskStatus.CANCELLED,
                "error": "Task was cancelled before start.",
                "started_at": started_at,
            }
        return {"status": TaskStatus.PLANNING, "error": None, "started_at": started_at}

    async def classify_intent(state: NexusGraphState) -> dict[str, Any]:
        intent, candidates = classifier.classify(state["query"])
        return {"intent": intent, "candidate_agents": candidates}

    async def plan_and_authorize(state: NexusGraphState) -> dict[str, Any]:
        plan = planner.build_plan(
            task_id=state["task_id"],
            identity=state["identity"],
            query=state["query"],
            intent=state["intent"],
            candidate_agents=state["candidate_agents"],
            customer_id=state.get("customer_id"),
        )
        try:
            authorized_plan, auth_contexts = await router.authorize_plan(
                identity=state["identity"],
                plan=plan,
            )
        except AuthorizationError as exc:
            return {
                "plan": plan.model_copy(update={"status": TaskStatus.FAILED}),
                "authorized_contexts": {},
                "status": TaskStatus.FAILED,
                "error": exc.message,
            }
        tasks_with_identity = [
            t.model_copy(update={"identity": state["identity"]}) for t in authorized_plan.sub_tasks
        ]
        return {
            "plan": authorized_plan.model_copy(
                update={"status": TaskStatus.RUNNING, "sub_tasks": tasks_with_identity}
            ),
            "authorized_contexts": auth_contexts,
            "status": TaskStatus.RUNNING,
        }

    def route_after_planning(
        state: NexusGraphState,
    ) -> Literal["execute_agents", "aggregate_and_validate", "finalize_error"]:
        if state.get("status") == TaskStatus.FAILED or state.get("error"):
            return "finalize_error"
        plan = state["plan"]
        if not plan.sub_tasks:
            return "aggregate_and_validate"
        return "execute_agents"

    async def execute_agents(state: NexusGraphState) -> dict[str, Any]:
        if state.get("cancelled"):
            return {"agent_responses": [], "status": TaskStatus.CANCELLED}
        responses = await execution_manager.execute_plan(
            plan=state["plan"],
            authorized_contexts=state.get("authorized_contexts", {}),
        )
        return {"agent_responses": responses}

    async def aggregate_and_validate(state: NexusGraphState) -> dict[str, Any]:
        identity = state.get("identity")
        corr_id = identity.request_id if identity is not None else None
        all_failed = bool(state.get("agent_responses")) and all(
            r.execution_status != "success" for r in state.get("agent_responses", [])
        )
        if state["plan"].denied_agents and not state["plan"].selected_agents:
            final_status = TaskStatus.REJECTED
        elif all_failed:
            final_status = TaskStatus.FAILED
        else:
            final_status = TaskStatus.COMPLETED
        aggregated = aggregator.aggregate(
            plan=state["plan"],
            responses=state.get("agent_responses", []),
            correlation_id=corr_id,
            final_status=final_status,
            started_at=state.get("started_at"),
            completed_at=datetime.now(UTC),
        )
        return {
            "aggregated_result": aggregated,
            "status": final_status,
            "plan": state["plan"].model_copy(update={"status": final_status}),
        }

    async def finalize_error(state: NexusGraphState) -> dict[str, Any]:
        return {"status": TaskStatus.FAILED}

    builder: StateGraph[NexusGraphState] = StateGraph(NexusGraphState)
    builder.add_node("initialize_task", initialize_task)
    builder.add_node("classify_intent", classify_intent)
    builder.add_node("plan_and_authorize", plan_and_authorize)
    builder.add_node("execute_agents", execute_agents)
    builder.add_node("aggregate_and_validate", aggregate_and_validate)
    builder.add_node("finalize_error", finalize_error)

    builder.add_edge(START, "initialize_task")
    builder.add_edge("initialize_task", "classify_intent")
    builder.add_edge("classify_intent", "plan_and_authorize")
    builder.add_conditional_edges(
        "plan_and_authorize",
        route_after_planning,
        {
            "execute_agents": "execute_agents",
            "aggregate_and_validate": "aggregate_and_validate",
            "finalize_error": "finalize_error",
        },
    )
    builder.add_edge("execute_agents", "aggregate_and_validate")
    builder.add_edge("aggregate_and_validate", END)
    builder.add_edge("finalize_error", END)

    return builder.compile(checkpointer=checkpointer or MemorySaver())
