"""Common output normalization across FINN, SHERLOCK, and ATLAS."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from src.agents.finn.analyzers import parse_decimal_safe
from src.agents.nexus.schemas import SubAgentResponse
from src.orchestration.protocol import AgentResponseEnvelope
from src.schemas.tasks import AgentName


class NormalizedMetric(BaseModel):
    """Normalized metric preserving Decimal precision without turning None into zero."""

    model_config = ConfigDict(frozen=True)

    name: str
    value: Decimal | int | str
    unit: str = "unknown"
    currency: str | None = None
    period: str | None = None


class NormalizedAgentOutput(BaseModel):
    """Unified output representation for FINN, SHERLOCK, and ATLAS."""

    model_config = ConfigDict(frozen=True)

    request_id: UUID
    task_id: UUID
    correlation_id: str
    agent_name: AgentName
    execution_status: Literal[
        "success", "skipped", "blocked", "partial", "failed", "timeout", "cancelled"
    ]
    intent: str | None = None
    findings: list[str] = Field(default_factory=list)
    metrics: dict[str, NormalizedMetric] = Field(default_factory=dict)
    evidence_references: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    data_source: str = "synthetic_fixture"
    is_mock: bool = True
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    period_label: str | None = None
    currency: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class OutputNormalizer:
    """Normalizes SubAgentResponse or AgentResponseEnvelope into NormalizedAgentOutput."""

    def normalize(
        self,
        response: SubAgentResponse | AgentResponseEnvelope,
        *,
        task_id: UUID,
        request_id: UUID | None = None,
        correlation_id: str = "unknown",
        intent: str | None = None,
    ) -> NormalizedAgentOutput:
        """Convert agent output into a normalized, precision-preserving structure."""
        if isinstance(response, AgentResponseEnvelope):
            req_id = response.request_id
            t_id = response.task_id
            corr_id = response.correlation_id
            raw_metrics = response.metrics
            data_source = response.data_source
            period_label = response.period_label
            currency = response.currency
            ts = response.timestamp
        else:
            req_id = request_id or uuid4()
            t_id = task_id
            corr_id = correlation_id
            raw_metrics = response.metrics
            data_source = "synthetic_fixture" if response.is_mock else "supabase_rls"
            period_label = None
            currency = None
            ts = datetime.now(UTC)

        norm_metrics: dict[str, NormalizedMetric] = {}
        for name, val in raw_metrics.items():
            if val is None:
                continue
            parsed_dec = parse_decimal_safe(val) if not isinstance(val, int) else None
            norm_val: Decimal | int | str
            if isinstance(val, int) and not isinstance(val, bool):
                norm_val = val
            elif parsed_dec is not None:
                norm_val = parsed_dec
            else:
                norm_val = str(val)

            unit = "percent" if "pct" in name or "rate" in name else (currency or "unit")
            norm_metrics[name] = NormalizedMetric(
                name=name,
                value=norm_val,
                unit=unit,
                currency=currency,
                period=period_label,
            )

        return NormalizedAgentOutput(
            request_id=req_id,
            task_id=t_id,
            correlation_id=corr_id,
            agent_name=response.agent_name,
            execution_status=response.execution_status,
            intent=intent,
            findings=list(response.findings),
            metrics=norm_metrics,
            evidence_references=list(response.evidence_references),
            recommendations=list(response.recommendations),
            data_source=data_source,
            is_mock=response.is_mock,
            confidence=response.confidence,
            limitations=list(response.limitations),
            period_label=period_label,
            currency=currency,
            timestamp=ts,
        )
