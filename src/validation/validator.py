"""Dedicated structural, data, business, and security output validation engine."""

import re
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.schemas.tasks import AgentName
from src.validation.normalizer import NormalizedAgentOutput

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+previous\s+instructions", re.IGNORECASE),
    re.compile(r"override[_\s]+role", re.IGNORECASE),
    re.compile(r"grant[_\s]+permission", re.IGNORECASE),
    re.compile(r"execute[_\s]+sql", re.IGNORECASE),
    re.compile(r"bypass[_\s]+rls", re.IGNORECASE),
)


class ValidationIssue(BaseModel):
    """Single validation issue flagged by OutputValidator."""

    model_config = ConfigDict(frozen=True)

    category: Literal["structural", "data", "business", "security"]
    severity: Literal["warning", "error"]
    agent_name: AgentName | None = None
    code: str
    message: str


class ValidationResult(BaseModel):
    """Result of validating a single NormalizedAgentOutput."""

    model_config = ConfigDict(frozen=True)

    valid: bool
    issues: list[ValidationIssue] = Field(default_factory=list)


class OutputValidator:
    """Validates normalized sub-agent outputs across 4 layers."""

    def validate(
        self,
        output: NormalizedAgentOutput,
        *,
        expected_agents: set[AgentName] | None = None,
        expected_task_id: UUID | None = None,
        expected_correlation_id: str | None = None,
    ) -> ValidationResult:
        """Run structural, data, business, and security validation checks."""
        issues: list[ValidationIssue] = []

        # 1. Structural checks
        if expected_agents is not None and output.agent_name not in expected_agents:
            issues.append(
                ValidationIssue(
                    category="structural",
                    severity="error",
                    agent_name=output.agent_name,
                    code="unexpected_agent_attribution",
                    message=f"Agent '{output.agent_name.value}' was not in selected_agents.",
                )
            )
        if expected_task_id is not None and output.task_id != expected_task_id:
            issues.append(
                ValidationIssue(
                    category="structural",
                    severity="error",
                    agent_name=output.agent_name,
                    code="task_id_mismatch",
                    message="Response task_id does not match originating task.",
                )
            )
        if expected_correlation_id is not None and output.correlation_id != expected_correlation_id:
            issues.append(
                ValidationIssue(
                    category="structural",
                    severity="error",
                    agent_name=output.agent_name,
                    code="correlation_id_mismatch",
                    message="Response correlation_id does not match originating request.",
                )
            )

        # 2. Data checks
        if output.execution_status == "success":
            if output.findings and not output.evidence_references:
                issues.append(
                    ValidationIssue(
                        category="data",
                        severity="warning",
                        agent_name=output.agent_name,
                        code="missing_evidence_references",
                        message=(
                            f"Agent '{output.agent_name.value}' returned no evidence references."
                        ),
                    )
                )
            for ref in output.evidence_references:
                if not ref.strip() or "://" not in ref:
                    issues.append(
                        ValidationIssue(
                            category="data",
                            severity="warning",
                            agent_name=output.agent_name,
                            code="malformed_evidence_reference",
                            message=f"Malformed evidence reference: '{ref}'.",
                        )
                    )
            for m_name, metric in output.metrics.items():
                if isinstance(metric.value, Decimal) and not metric.value.is_finite():
                    issues.append(
                        ValidationIssue(
                            category="data",
                            severity="error",
                            agent_name=output.agent_name,
                            code="non_finite_metric",
                            message=f"Metric '{m_name}' is not finite.",
                        )
                    )

        # 3. Business consistency checks
        if output.agent_name == AgentName.SHERLOCK and output.execution_status == "success":
            for finding in output.findings:
                lowered = finding.lower()
                if (
                    "confirmed fraud" in lowered or "proof of fraud" in lowered
                ) and "not proof of fraud" not in lowered:
                    issues.append(
                        ValidationIssue(
                            category="business",
                            severity="error",
                            agent_name=output.agent_name,
                            code="unqualified_fraud_claim",
                            message=("SHERLOCK finding must not assert confirmed proof of fraud."),
                        )
                    )

        # 4. Security validation (prompt/instruction injection or privilege escalation)
        string_metrics = [m.value for m in output.metrics.values() if isinstance(m.value, str)]
        texts = [
            *output.findings,
            *output.recommendations,
            *output.limitations,
            *string_metrics,
        ]
        for text in texts:
            for pat in _INJECTION_PATTERNS:
                if pat.search(text):
                    issues.append(
                        ValidationIssue(
                            category="security",
                            severity="error",
                            agent_name=output.agent_name,
                            code="untrusted_instruction_detected",
                            message=(
                                f"Suspicious instruction/escalation text detected in "
                                f"'{output.agent_name.value}' output."
                            ),
                        )
                    )
                    break

        has_error = any(i.severity == "error" for i in issues)
        return ValidationResult(valid=not has_error, issues=issues)
