"""Result aggregator, normalizer, validator, and conflict detector for NEXUS."""

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from src.agents.nexus.schemas import (
    AggregatedTaskResult,
    ConflictItem,
    ExecutionMetrics,
    ExecutionPlan,
    IntentCategory,
    OrchestratorExecutionTrace,
    SubAgentResponse,
)
from src.orchestration.protocol import AgentResponseEnvelope
from src.schemas.tasks import AgentName, TaskStatus
from src.validation.normalizer import NormalizedAgentOutput, OutputNormalizer
from src.validation.validator import OutputValidator


class ResultAggregator:
    """Validates sub-agent outputs, detects conflicts, and builds unified results."""

    def __init__(
        self,
        *,
        normalizer: OutputNormalizer | None = None,
        validator: OutputValidator | None = None,
    ) -> None:
        self._normalizer = normalizer or OutputNormalizer()
        self._validator = validator or OutputValidator()

    def aggregate(
        self,
        *,
        plan: ExecutionPlan,
        responses: Sequence[SubAgentResponse | AgentResponseEnvelope],
        correlation_id: str | None = None,
        final_status: TaskStatus | None = None,
        started_at: datetime | None = None,
        completed_at: datetime | None = None,
    ) -> AggregatedTaskResult:
        """Validate, normalize, cross-check, and combine sub-agent responses."""
        findings: list[dict[str, Any]] = []
        finding_index_by_key: dict[str, int] = {}
        evidence_references: list[dict[str, Any]] = []
        recommendations: list[dict[str, Any]] = []
        metrics: dict[str, Any] = {}
        limitations: list[str] = []
        confidences: list[float] = []
        successful_agents: list[AgentName] = []
        skipped_agents: list[AgentName] = []
        blocked_agents: list[AgentName] = []
        failed_agents: list[AgentName] = []
        successful_tool_count = 0
        failed_tool_count = 0
        has_failure = False
        data_sources: dict[str, str] = {}
        structured_outputs: dict[str, Any] = {}
        validation_issues: list[dict[str, Any]] = []
        validated_outputs: list[NormalizedAgentOutput] = []

        if plan.denied_agents:
            denied_names = ", ".join(a.value for a in plan.denied_agents)
            limitations.append(
                f"Role '{plan.dashboard_role.value}' is not authorized to invoke: {denied_names}."
            )

        if not plan.selected_agents:
            if plan.intent == IntentCategory.UNRELATED:
                limitations.append(
                    "Query was classified as unrelated to financial intelligence, "
                    "fraud investigation, or business analytics; no sub-agent applies."
                )
            else:
                limitations.append("No permitted sub-agents were selected for this request.")

        expected_agents = set(plan.selected_agents) if plan.selected_agents else None

        for raw_resp in responses:
            if isinstance(raw_resp, AgentResponseEnvelope):
                parsed: SubAgentResponse | AgentResponseEnvelope = raw_resp
            else:
                try:
                    parsed = SubAgentResponse.model_validate(raw_resp)
                except ValidationError as exc:
                    has_failure = True
                    if isinstance(raw_resp, dict):
                        raw_agent = raw_resp.get("agent_name")
                        if isinstance(raw_agent, str) and raw_agent in {a.value for a in AgentName}:
                            failed_agents.append(AgentName(raw_agent))
                    limitations.append(
                        f"Invalid sub-agent response schema rejected: {exc.error_count()} error(s)."
                    )
                    validation_issues.append(
                        {
                            "category": "structural",
                            "severity": "error",
                            "code": "invalid_response_schema",
                            "message": f"Rejected malformed schema ({exc.error_count()} error(s)).",
                        }
                    )
                    continue

            normalized = self._normalizer.normalize(
                parsed,
                task_id=plan.task_id,
                correlation_id=correlation_id or "unknown",
                intent=plan.intent.value,
            )

            val_res = self._validator.validate(
                normalized,
                expected_agents=expected_agents,
                expected_task_id=plan.task_id,
                expected_correlation_id=correlation_id,
            )
            for issue in val_res.issues:
                validation_issues.append(issue.model_dump(mode="json"))
                if issue.severity == "warning":
                    limitations.append(issue.message)

            if not val_res.valid:
                failed_agents.append(normalized.agent_name)
                limitations.append(
                    f"Output from '{normalized.agent_name.value}' failed validation "
                    "and was rejected."
                )
                continue

            if normalized.execution_status == "skipped":
                skipped_agents.append(normalized.agent_name)
                limitations.extend(normalized.limitations)
                continue

            if normalized.execution_status == "blocked":
                blocked_agents.append(normalized.agent_name)
                limitations.extend(normalized.limitations)
                continue

            if normalized.execution_status not in {"success", "partial"}:
                has_failure = True
                failed_agents.append(normalized.agent_name)
                if isinstance(raw_resp, SubAgentResponse):
                    failed_tool_count += raw_resp.failed_tool_count
                limitations.extend(normalized.limitations)
                continue

            successful_agents.append(normalized.agent_name)
            if isinstance(raw_resp, SubAgentResponse):
                successful_tool_count += raw_resp.successful_tool_count
                failed_tool_count += raw_resp.failed_tool_count
                if raw_resp.structured_payload is not None:
                    structured_outputs[normalized.agent_name.value] = raw_resp.structured_payload
            validated_outputs.append(normalized)
            data_sources[normalized.agent_name.value] = normalized.data_source
            confidences.append(normalized.confidence)
            limitations.extend(normalized.limitations)

            for finding in normalized.findings:
                dedup_key = finding.strip().lower()
                existing_idx = finding_index_by_key.get(dedup_key)
                if existing_idx is not None:
                    existing_entry = findings[existing_idx]
                    sources: list[str] = existing_entry.setdefault(
                        "source_agents", [existing_entry["source_agent"]]
                    )
                    if normalized.agent_name.value not in sources:
                        sources.append(normalized.agent_name.value)
                    continue
                finding_index_by_key[dedup_key] = len(findings)
                findings.append(
                    {
                        "source_agent": normalized.agent_name.value,
                        "source_agents": [normalized.agent_name.value],
                        "finding": finding,
                    }
                )
            for ref in normalized.evidence_references:
                evidence_references.append(
                    {"source_agent": normalized.agent_name.value, "reference": ref}
                )
            for rec in normalized.recommendations:
                recommendations.append(
                    {"source_agent": normalized.agent_name.value, "recommendation": rec}
                )

            if parsed.metrics:
                metrics[normalized.agent_name.value] = dict(parsed.metrics)

        conflicts = self._detect_conflicts(validated_outputs)
        finding_confidence = (
            round(sum(confidences) / len(confidences), 3) if confidences else 0.0
        )
        if conflicts and finding_confidence > 0.0:
            finding_confidence = round(max(0.1, finding_confidence - 0.15), 3)
        overall_confidence = finding_confidence

        resolved_status = final_status
        if resolved_status is None:
            if plan.denied_agents and not plan.selected_agents:
                resolved_status = TaskStatus.REJECTED
            elif (
                responses
                and not successful_agents
                and (blocked_agents or skipped_agents)
                and not failed_agents
            ):
                resolved_status = TaskStatus.BLOCKED
            elif responses and not successful_agents:
                resolved_status = TaskStatus.FAILED
            elif successful_agents and (
                skipped_agents or blocked_agents or failed_agents or has_failure
            ):
                resolved_status = TaskStatus.PARTIAL
            else:
                resolved_status = TaskStatus.COMPLETED

        selected_count = len(plan.selected_agents)
        started_count = len(responses)
        completed_count = len(successful_agents)
        success_rate = round(completed_count / selected_count, 3) if selected_count > 0 else 0.0
        exec_metrics = ExecutionMetrics(
            selected_agent_count=selected_count,
            started_agent_count=started_count,
            completed_agent_count=completed_count,
            skipped_agent_count=len(skipped_agents),
            blocked_agent_count=len(blocked_agents),
            failed_agent_count=len(failed_agents),
            successful_tool_count=successful_tool_count,
            failed_tool_count=failed_tool_count,
            agent_execution_success_rate=success_rate,
            finding_confidence=finding_confidence,
        )

        trace = OrchestratorExecutionTrace(
            orchestrator=AgentName.NEXUS,
            orchestration_status=resolved_status,
            selected_sub_agents=list(plan.selected_agents),
            execution_strategy=plan.execution_strategy,
            successful_agents=list(successful_agents),
            skipped_agents=list(skipped_agents),
            blocked_agents=list(blocked_agents),
            failed_agents=list(failed_agents),
            started_at=started_at,
            completed_at=completed_at or datetime.now(UTC),
        )

        return AggregatedTaskResult(
            task_id=plan.task_id,
            intent=plan.intent,
            selected_agents=plan.selected_agents,
            successful_agents=successful_agents,
            skipped_agents=skipped_agents,
            blocked_agents=blocked_agents,
            failed_agents=failed_agents,
            execution_strategy=plan.execution_strategy,
            findings=findings,
            evidence_references=evidence_references,
            recommendations=recommendations,
            metrics=metrics,
            conflicts=conflicts,
            unresolved_conflicts=conflicts,
            data_sources=data_sources,
            structured_outputs=structured_outputs,
            validation_issues=validation_issues,
            overall_confidence=overall_confidence,
            limitations=limitations,
            partial_success=bool(successful_agents)
            and (
                has_failure
                or bool(failed_agents)
                or bool(skipped_agents)
                or bool(blocked_agents)
            ),
            contains_mock_data=any(r.is_mock for r in validated_outputs),
            execution_trace=trace,
            execution_metrics=exec_metrics,
        )

    def _detect_conflicts(self, outputs: list[NormalizedAgentOutput]) -> list[ConflictItem]:
        """Detect behavioral, metric, period, currency, and data-source conflicts."""
        by_agent = {o.agent_name: o for o in outputs}
        conflicts: list[ConflictItem] = []

        # 1. FINN vs SHERLOCK behavioral tension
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

        # 2. Cross-agent metric value discrepancies & currency ambiguity (without averaging!)
        if len(outputs) >= 2:
            for idx, first in enumerate(outputs):
                for second in outputs[idx + 1 :]:
                    for m_name, m1 in first.metrics.items():
                        m2 = second.metrics.get(m_name)
                        if m2 is None:
                            continue
                        if not (isinstance(m1.value, Decimal) and isinstance(m2.value, Decimal)):
                            continue
                        if m1.currency != m2.currency and (
                            m1.currency is None or m2.currency is None
                        ):
                            c1 = m1.currency or "unspecified"
                            c2 = m2.currency or "unspecified"
                            conflicts.append(
                                ConflictItem(
                                    agents=[first.agent_name, second.agent_name],
                                    description=(
                                        f"Ambiguous currency for metric '{m_name}': "
                                        f"{first.agent_name.value}={m1.value} ({c1}) vs "
                                        f"{second.agent_name.value}={m2.value} ({c2}); "
                                        "missing and explicit currencies cannot be assumed equal."
                                    ),
                                    severity="medium",
                                )
                            )
                        elif m1.currency == m2.currency and m1.value != m2.value:
                            conflicts.append(
                                ConflictItem(
                                    agents=[first.agent_name, second.agent_name],
                                    description=(
                                        f"Conflicting values for metric '{m_name}': "
                                        f"{first.agent_name.value}={m1.value} vs "
                                        f"{second.agent_name.value}={m2.value}."
                                    ),
                                    severity="high",
                                )
                            )

        # 3. Period, currency, and mock/live data-source mismatches
        periods = {o.period_label for o in outputs if o.period_label}
        if len(periods) > 1:
            conflicts.append(
                ConflictItem(
                    agents=[o.agent_name for o in outputs if o.period_label],
                    description=(
                        f"Agents analyzed different periods: {', '.join(sorted(periods))}."
                    ),
                    severity="low",
                )
            )

        currencies = {o.currency for o in outputs if o.currency and o.currency != "UNKNOWN"}
        if len(currencies) > 1:
            conflicts.append(
                ConflictItem(
                    agents=[o.agent_name for o in outputs if o.currency],
                    description=(
                        f"Incompatible currencies across agents: {', '.join(sorted(currencies))}."
                    ),
                    severity="medium",
                )
            )

        mock_flags = {o.is_mock for o in outputs}
        if len(mock_flags) > 1:
            conflicts.append(
                ConflictItem(
                    agents=[o.agent_name for o in outputs],
                    description="Mixed synthetic (is_mock=True) and live (is_mock=False) sources.",
                    severity="high",
                )
            )

        return conflicts
