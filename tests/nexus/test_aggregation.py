"""Tests for NEXUS ResultAggregator: validation, conflicts, missing evidence."""

from typing import Any
from uuid import uuid4

from src.agents.nexus.schemas import (
    ExecutionPlan,
    ExecutionStrategy,
    IntentCategory,
    SubAgentResponse,
)
from src.identity.models import DashboardRole
from src.schemas.tasks import AgentName
from src.validation.aggregator import ResultAggregator


def _plan(*agents: AgentName) -> ExecutionPlan:
    return ExecutionPlan(
        task_id=uuid4(),
        user_id=uuid4(),
        dashboard_role=DashboardRole.ADMIN,
        intent=IntentCategory.MULTI_DOMAIN,
        candidate_agents=list(agents),
        selected_agents=list(agents),
        execution_strategy=ExecutionStrategy.PARALLEL,
    )


def test_aggregator_preserves_source_and_separates_evidence_from_recommendations() -> None:
    agg = ResultAggregator()
    result = agg.aggregate(
        plan=_plan(AgentName.FINN, AgentName.SHERLOCK),
        responses=[
            SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="success",
                findings=["Stable monthly cashflow"],
                evidence_references=["mock://finn/1"],
                recommendations=["Review savings rate"],
                confidence=0.8,
            ),
            SubAgentResponse(
                agent_name=AgentName.SHERLOCK,
                execution_status="success",
                findings=["Velocity anomaly indicator detected (not proof of fraud)"],
                evidence_references=["mock://sherlock/1"],
                recommendations=["Escalate for human analyst review"],
                confidence=0.7,
            ),
        ],
    )
    assert len(result.findings) == 2
    assert result.findings[0]["source_agent"] == "finn"
    assert result.findings[1]["source_agent"] == "sherlock"
    assert len(result.evidence_references) == 2
    assert len(result.recommendations) == 2
    # Conflict detected between FINN "stable" and SHERLOCK "anomaly indicator"
    assert len(result.conflicts) == 1
    assert result.overall_confidence < 0.75


def test_aggregator_rejects_invalid_schema_and_handles_missing_evidence() -> None:
    agg = ResultAggregator()
    invalid_payload: Any = {"agent_name": "finn", "confidence": 5.0}
    result = agg.aggregate(
        plan=_plan(AgentName.FINN, AgentName.ATLAS),
        responses=[
            invalid_payload,
            SubAgentResponse(
                agent_name=AgentName.ATLAS,
                execution_status="success",
                findings=["Merchant volume stable"],
                evidence_references=[],
                confidence=0.8,
            ),
        ],
    )
    assert result.partial_success is True
    assert any("Invalid sub-agent response schema" in lim for lim in result.limitations)
    assert any("no evidence references" in lim for lim in result.limitations)
