"""LangGraph StateGraph state definition for NEXUS orchestration."""

from datetime import datetime
from typing import TypedDict
from uuid import UUID

from src.agents.nexus.schemas import (
    AggregatedTaskResult,
    ExecutionPlan,
    IntentCategory,
    SubAgentResponse,
)
from src.identity.models import IdentityContext
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName, TaskStatus


class NexusGraphState(TypedDict, total=False):
    """Typed shared state passed between NEXUS LangGraph nodes."""

    task_id: UUID
    identity: IdentityContext
    query: str
    customer_id: str | UUID | None
    intent: IntentCategory
    candidate_agents: list[AgentName]
    plan: ExecutionPlan
    authorized_contexts: dict[AgentName, AgentExecutionContext]
    agent_responses: list[SubAgentResponse]
    aggregated_result: AggregatedTaskResult
    status: TaskStatus
    error: str | None
    cancelled: bool
    started_at: datetime
