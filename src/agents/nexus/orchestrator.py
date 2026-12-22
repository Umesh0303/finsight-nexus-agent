"""NEXUS Autonomous Orchestrator service wrapper."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from src.agents.atlas.agent import AtlasAgent
from src.agents.atlas.data_provider import GatewayAtlasDataProvider
from src.agents.finn.agent import FinnAgent
from src.agents.finn.data_provider import GatewayFinancialDataProvider
from src.agents.interfaces import SubAgentAdapter
from src.agents.nexus.action_planner import (
    ActionPlanningError,
    ActionPlanRequest,
    DeterministicActionPlanner,
)
from src.agents.nexus.classifier import IntentClassifier
from src.agents.nexus.decision_engine import (
    DecisionRequest,
    DecisionResult,
    DecisionStatus,
    DeterministicDecisionEngine,
)
from src.agents.nexus.planner import TaskPlanner
from src.agents.nexus.router import AgentRouter
from src.agents.nexus.schemas import AggregatedTaskResult, ExecutionPlan
from src.agents.sherlock.agent import SherlockAgent
from src.agents.sherlock.data_provider import GatewayFraudDataProvider
from src.api.exceptions import AuthorizationError
from src.approvals.engine import ApprovalEngineError, HumanInTheLoopApprovalEngine
from src.approvals.risk_policy_evaluator import (
    DeterministicRiskPolicyEvaluator,
    PolicyEvaluationRequest,
    PolicyEvaluationStatus,
)
from src.approvals.schemas import ApprovalRequest
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase
from src.data_access.live_tool_fetchers import PostgresReadOnlyToolSource
from src.execution.schemas import ActionProposal
from src.identity.models import IdentityContext
from src.integrations.gemini_client import GeminiLLMClient
from src.integrations.interfaces import LLMClient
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
        settings: Settings | None = None,
        postgres_db: PostgresDatabase | None = None,
        max_concurrency: int = 3,
        timeout_seconds: float = 5.0,
        max_retries: int = 1,
    ) -> None:
        self._classifier = IntentClassifier()
        self._planner = TaskPlanner()
        self._router = AgentRouter(permission_engine)
        self._permission_engine = permission_engine
        llm_client: LLMClient | None = (
            GeminiLLMClient(settings)
            if settings is not None and settings.gemini_api_key.get_secret_value()
            else None
        )
        if adapters is not None:
            resolved_adapters = adapters
        elif settings is not None and settings.enable_live_agent_data:
            if postgres_db is None:
                raise RuntimeError(
                    "enable_live_agent_data=True requires an initialized PostgresDatabase."
                )
            live_source = PostgresReadOnlyToolSource(postgres_db)
            resolved_adapters = {
                AgentName.FINN: FinnAgent(
                    permission_engine=permission_engine,
                    data_provider=GatewayFinancialDataProvider(
                        permission_engine=permission_engine,
                        tool_registry=live_source.as_finn_registry(),
                        data_source="supabase_postgres",
                        is_mock=False,
                    ),
                    llm_client=llm_client,
                ),
                AgentName.SHERLOCK: SherlockAgent(
                    permission_engine=permission_engine,
                    data_provider=GatewayFraudDataProvider(
                        permission_engine=permission_engine,
                        tool_registry=live_source.as_sherlock_registry(),
                        data_source="supabase_postgres",
                        is_mock=False,
                    ),
                    llm_client=llm_client,
                ),
                AgentName.ATLAS: AtlasAgent(
                    permission_engine=permission_engine,
                    data_provider=GatewayAtlasDataProvider(
                        permission_engine=permission_engine,
                        tool_registry=live_source.as_atlas_registry(),
                        data_source="supabase_postgres",
                        is_mock=False,
                    ),
                    llm_client=llm_client,
                ),
            }
        else:
            resolved_adapters = {
                AgentName.FINN: FinnAgent(
                    permission_engine=permission_engine,
                    llm_client=llm_client,
                ),
                AgentName.SHERLOCK: SherlockAgent(
                    permission_engine=permission_engine,
                    llm_client=llm_client,
                ),
                AgentName.ATLAS: AtlasAgent(
                    permission_engine=permission_engine,
                    llm_client=llm_client,
                ),
            }
        self._execution_manager = ExecutionManager(
            adapters=resolved_adapters,
            audit_service=getattr(permission_engine, "_audit", None),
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
        customer_id: str | UUID | None = None,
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

    async def evaluate_and_plan_action(
        self,
        *,
        task_id: UUID,
        correlation_id: str,
        identity: IdentityContext,
        aggregated_result: AggregatedTaskResult,
        target_resource_id: str,
        proposed_parameters: dict[str, Any],
        approval_engine: HumanInTheLoopApprovalEngine | None = None,
        requested_action_hint: str | None = None,
        now: datetime | None = None,
    ) -> "NexusActionPipelineResult":
        """Run Phase 8 Steps 2-5 (Decision -> Planner -> Policy -> Pending Approval).

        Never approves or executes actions; pauses in TaskStatus.AWAITING_APPROVAL
        when human approval is required.
        """
        eval_time = now or datetime.now(UTC)
        decision_engine = DeterministicDecisionEngine()
        decision = decision_engine.evaluate(
            DecisionRequest(
                task_id=task_id,
                correlation_id=correlation_id,
                identity=identity,
                aggregated_result=aggregated_result,
                requested_action_hint=requested_action_hint,
                evaluated_at=eval_time,
            )
        )
        if decision.status != DecisionStatus.ACTION_JUSTIFIED:
            task_status = (
                TaskStatus.COMPLETED
                if decision.status == DecisionStatus.NO_ACTION_REQUIRED
                else (
                    TaskStatus.REJECTED
                    if decision.status == DecisionStatus.ACTION_NOT_PERMITTED
                    else TaskStatus.FAILED
                )
            )
            return NexusActionPipelineResult(
                task_status=task_status,
                decision_result=decision,
                action_proposal=None,
                approval_request=None,
            )

        planner = DeterministicActionPlanner()
        try:
            proposal = planner.plan(
                ActionPlanRequest(
                    decision_result=decision,
                    identity=identity,
                    target_resource_id=target_resource_id,
                    proposed_parameters=proposed_parameters,
                    planned_at=eval_time,
                )
            )
        except ActionPlanningError as exc:
            return NexusActionPipelineResult(
                task_status=TaskStatus.FAILED,
                decision_result=decision,
                action_proposal=None,
                approval_request=None,
                error=f"{exc.reason_code}: {exc}",
            )

        policy_evaluator = DeterministicRiskPolicyEvaluator(
            permission_engine=self._permission_engine
        )
        policy_result = await policy_evaluator.evaluate_with_permission_engine(
            PolicyEvaluationRequest(
                proposal=proposal,
                identity=identity,
                evaluated_at=eval_time,
            )
        )
        if (
            not policy_result.policy_allowed
            or policy_result.status != PolicyEvaluationStatus.APPROVAL_REQUIRED
        ):
            reason_code = (
                policy_result.rejection_reasons[0].code
                if policy_result.rejection_reasons
                else "policy_denied"
            )
            reason_msg = (
                policy_result.rejection_reasons[0].message
                if policy_result.rejection_reasons
                else "Action proposal denied by Risk & Policy Evaluator."
            )
            task_status = (
                TaskStatus.REJECTED
                if policy_result.status == PolicyEvaluationStatus.POLICY_DENIED
                else TaskStatus.FAILED
            )
            return NexusActionPipelineResult(
                task_status=task_status,
                decision_result=decision,
                action_proposal=None,
                approval_request=None,
                error=f"{reason_code}: {reason_msg}",
            )

        if approval_engine is None:
            return NexusActionPipelineResult(
                task_status=TaskStatus.FAILED,
                decision_result=decision,
                action_proposal=None,
                approval_request=None,
                error="approval_engine_unavailable: ApprovalEngine is required to queue actions.",
            )

        try:
            approval_req = await approval_engine.create_approval_request(
                proposal=proposal,
                identity=identity,
                now=eval_time,
            )
        except ApprovalEngineError as exc:
            return NexusActionPipelineResult(
                task_status=TaskStatus.REJECTED if exc.status_code == 403 else TaskStatus.FAILED,
                decision_result=decision,
                action_proposal=None,
                approval_request=None,
                error=f"{exc.reason_code}: {exc}",
            )
        return NexusActionPipelineResult(
            task_status=TaskStatus.AWAITING_APPROVAL,
            decision_result=decision,
            action_proposal=proposal,
            approval_request=approval_req,
        )


class NexusActionPipelineResult(BaseModel):
    """Structured result of NEXUS Phase 8 decision, planning, and approval-queueing."""

    model_config = ConfigDict(frozen=True)

    task_status: TaskStatus
    decision_result: DecisionResult
    action_proposal: ActionProposal | None = None
    approval_request: ApprovalRequest | None = None
    error: str | None = None
