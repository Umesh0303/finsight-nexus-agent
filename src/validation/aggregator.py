"""Result aggregator and validator for NEXUS multi-agent outputs."""

from typing import Any

from pydantic import ValidationError

from src.agents.nexus.schemas import (
    AggregatedTaskResult,
    ConflictItem,
    ExecutionPlan,
    SubAgentResponse,
)
from src.schemas.tasks import AgentName


class ResultAggregator:
    """Validates sub-agent outputs, detects conflicts, and builds unified results."""

    def aggregate(
        self,
        *,
        plan: ExecutionPlan,
        responses: list[SubAgentResponse],
    ) -> AggregatedTaskResult:
        """Validate, combine, and cross-check sub-agent responses without inventing data."""
        findings: list[dict[str, Any]] = []
        evidence_references: list[dict[str, Any]] = []
        recommendations: list[dict[str, Any]] = []
        metrics: dict[str, Any] = {}
        limitations: list[str] = []
        confidences: list[float] = []
        has_failure = False
        has_success = False
        validated_responses: list[SubAgentResponse] = []

        if plan.denied_agents:
            denied_names = ", ".join(a.value for a in plan.denied_agents)
            limitations.append(
                f"Role '{plan.dashboard_role.value}' is not authorized to invoke: {denied_names}."
            )

        if not plan.selected_agents:
            limitations.append("No permitted sub-agents were selected for this request.")

        for raw_resp in responses:
            try:
                resp = SubAgentResponse.model_validate(raw_resp)
            except ValidationError as exc:
                has_failure = True
                limitations.append(
                    f"Invalid sub-agent response schema rejected: {exc.error_count()} error(s)."
                )
                continue

            if resp.execution_status != "success":
                has_failure = True
                limitations.extend(resp.limitations)
                continue

            validated_responses.append(resp)

            has_success = True
            confidences.append(resp.confidence)
            limitations.extend(resp.limitations)

            for finding in resp.findings:
                findings.append({"source_agent": resp.agent_name.value, "finding": finding})
            for ref in resp.evidence_references:
                evidence_references.append(
                    {"source_agent": resp.agent_name.value, "reference": ref}
                )
            for rec in resp.recommendations:
                recommendations.append(
                    {"source_agent": resp.agent_name.value, "recommendation": rec}
                )
            if resp.metrics:
                metrics[resp.agent_name.value] = dict(resp.metrics)

            if not resp.evidence_references:
                limitations.append(
                    f"Agent '{resp.agent_name.value}' returned no evidence references."
                )

        conflicts = self._detect_conflicts(validated_responses)
        overall_confidence = round(sum(confidences) / len(confidences), 3) if confidences else 0.0
        if conflicts and overall_confidence > 0.0:
            overall_confidence = round(max(0.1, overall_confidence - 0.15), 3)

        return AggregatedTaskResult(
            task_id=plan.task_id,
            intent=plan.intent,
            selected_agents=plan.selected_agents,
            execution_strategy=plan.execution_strategy,
            findings=findings,
            evidence_references=evidence_references,
            recommendations=recommendations,
            metrics=metrics,
            conflicts=conflicts,
            overall_confidence=overall_confidence,
            limitations=limitations,
            partial_success=has_success and has_failure,
            contains_mock_data=(
                any(r.is_mock for r in validated_responses) if validated_responses else True
            ),
        )

    def _detect_conflicts(self, responses: list[SubAgentResponse]) -> list[ConflictItem]:
        """Detect cross-agent tensions (e.g., FINN normal cashflow vs SHERLOCK anomaly)."""
        by_agent = {r.agent_name: r for r in responses if r.execution_status == "success"}
        conflicts: list[ConflictItem] = []

        finn = by_agent.get(AgentName.FINN)
        sherlock = by_agent.get(AgentName.SHERLOCK)
        if finn and sherlock:
            finn_text = " ".join(finn.findings).lower()
            sherlock_text = " ".join(sherlock.findings).lower()
            finn_normal = any(word in finn_text for word in ("stable", "normal", "healthy"))
            sherlock_alert = any(
                word in sherlock_text for word in ("anomaly", "suspicious", "velocity", "indicator")
            )
            if finn_normal and sherlock_alert:
                conflicts.append(
                    ConflictItem(
                        agents=[AgentName.FINN, AgentName.SHERLOCK],
                        description=(
                            "FINN reports stable/normal financial patterns while SHERLOCK "
                            "flagged anomaly indicators; human analyst review is recommended."
                        ),
                        severity="medium",
                    )
                )
        return conflicts
