"""Pydantic v2 schemas for NEXUS orchestration, planning, and sub-agent contracts."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from src.identity.models import DashboardRole, IdentityContext
from src.schemas.tasks import AgentName, TaskStatus


class IntentCategory(StrEnum):
    """High-level request intent categories classified by NEXUS."""

    FINANCIAL_INTELLIGENCE = "financial_intelligence"
    FRAUD_INVESTIGATION = "fraud_investigation"
    BUSINESS_INTELLIGENCE = "business_intelligence"
    MULTI_DOMAIN = "multi_domain"
    UNRELATED = "unrelated"


class ExecutionStrategy(StrEnum):
    """Execution topology selected by NEXUS task planner."""

    SINGLE = "single"
    PARALLEL = "parallel"
    SEQUENTIAL = "sequential"
    NONE = "none"


class SubAgentTaskInput(BaseModel):
    """Typed task dispatch contract from NEXUS to a sub-agent."""

    model_config = ConfigDict(frozen=True)

    task_id: UUID
    sub_task_id: UUID = Field(default_factory=uuid4)
    target_agent: AgentName
    objective: str
    customer_id: str | UUID | None = None
    scoped_customer_ids: tuple[str | UUID, ...] | None = None
    depends_on: list[AgentName] = Field(default_factory=list)
    upstream_context: dict[str, Any] = Field(default_factory=dict)
    identity: IdentityContext | None = Field(default=None, exclude=True)


class SubAgentResponse(BaseModel):
    """Typed output contract returned by FINN, SHERLOCK, and ATLAS."""

    model_config = ConfigDict(frozen=True)

    agent_name: AgentName
    execution_status: Literal[
        "success", "skipped", "blocked", "partial", "failed", "timeout", "cancelled"
    ]
    findings: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    metrics: dict[str, float | int | str] = Field(default_factory=dict)
    recommendations: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    execution_duration_ms: float = Field(default=0.0, ge=0.0)
    is_mock: bool = True
    invoked_tools: list[str] = Field(default_factory=list)
    successful_tool_count: int = Field(default=0, ge=0)
    failed_tool_count: int = Field(default=0, ge=0)
    skip_or_block_reason: str | None = None
    structured_payload: dict[str, Any] | None = None


class ExecutionPlan(BaseModel):
    """Structured execution plan produced by NEXUS."""

    task_id: UUID
    user_id: UUID
    dashboard_role: DashboardRole
    intent: IntentCategory
    candidate_agents: list[AgentName] = Field(default_factory=list)
    selected_agents: list[AgentName] = Field(default_factory=list)
    denied_agents: list[AgentName] = Field(default_factory=list)
    execution_strategy: ExecutionStrategy
    required_permissions: list[str] = Field(default_factory=list)
    sub_tasks: list[SubAgentTaskInput] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.PLANNING
    metadata: dict[str, Any] = Field(default_factory=dict)


class ConflictItem(BaseModel):
    """Detected contradiction or tension across sub-agent outputs."""

    model_config = ConfigDict(frozen=True)

    agents: list[AgentName]
    description: str
    severity: Literal["low", "medium", "high"] = "medium"


class ExecutionMetrics(BaseModel):
    """Separated execution, tool-invocation, and confidence measurements."""

    model_config = ConfigDict(frozen=True)

    selected_agent_count: int = Field(default=0, ge=0)
    started_agent_count: int = Field(default=0, ge=0)
    completed_agent_count: int = Field(default=0, ge=0)
    skipped_agent_count: int = Field(default=0, ge=0)
    blocked_agent_count: int = Field(default=0, ge=0)
    failed_agent_count: int = Field(default=0, ge=0)
    successful_tool_count: int = Field(default=0, ge=0)
    failed_tool_count: int = Field(default=0, ge=0)
    agent_execution_success_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    finding_confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class OrchestratorExecutionTrace(BaseModel):
    """Explicit orchestration trace identifying NEXUS and sub-agent execution."""

    model_config = ConfigDict(frozen=True)

    orchestrator: AgentName = AgentName.NEXUS
    orchestration_status: TaskStatus
    selected_sub_agents: list[AgentName] = Field(default_factory=list)
    execution_strategy: ExecutionStrategy
    successful_agents: list[AgentName] = Field(default_factory=list)
    skipped_agents: list[AgentName] = Field(default_factory=list)
    blocked_agents: list[AgentName] = Field(default_factory=list)
    failed_agents: list[AgentName] = Field(default_factory=list)
    started_at: datetime | None = None
    completed_at: datetime | None = None


class AggregatedTaskResult(BaseModel):
    """Unified, validated response returned by NEXUS."""

    task_id: UUID
    intent: IntentCategory
    selected_agents: list[AgentName]
    successful_agents: list[AgentName] = Field(default_factory=list)
    skipped_agents: list[AgentName] = Field(default_factory=list)
    blocked_agents: list[AgentName] = Field(default_factory=list)
    failed_agents: list[AgentName] = Field(default_factory=list)
    execution_strategy: ExecutionStrategy
    findings: list[dict[str, Any]] = Field(default_factory=list)
    evidence_references: list[dict[str, Any]] = Field(default_factory=list)
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    conflicts: list[ConflictItem] = Field(default_factory=list)
    unresolved_conflicts: list[ConflictItem] = Field(default_factory=list)
    data_sources: dict[str, str] = Field(default_factory=dict)
    structured_outputs: dict[str, Any] = Field(default_factory=dict)
    validation_issues: list[dict[str, Any]] = Field(default_factory=list)
    overall_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    partial_success: bool = False
    contains_mock_data: bool = True
    execution_trace: OrchestratorExecutionTrace | None = None
    execution_metrics: ExecutionMetrics | None = None
