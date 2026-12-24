"""SHERLOCK Fraud Detection & Investigation Agent implementation."""

import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
from src.agents.sherlock.classifier import FraudIntentClassifier
from src.agents.sherlock.data_provider import (
    FraudDataProvider,
    GatewayFraudDataProvider,
)
from src.agents.sherlock.detectors import AnomalyDetector, DetectedSignal, DetectorThresholds
from src.agents.sherlock.risk_scorer import RiskScorer, RiskScoringConfig
from src.agents.sherlock.schemas import (
    InvestigationRiskLevel,
    RiskAssessment,
    RiskTier,
    SherlockInvestigationResponse,
)
from src.api.exceptions import AuthorizationError
from src.identity.models import IdentityContext
from src.integrations.interfaces import LLMClient
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName


class SherlockAgent:
    """Fraud Detection & Investigation Agent (non-conclusive, read-only)."""

    def __init__(
        self,
        *,
        permission_engine: PermissionEngine,
        data_provider: FraudDataProvider | None = None,
        classifier: FraudIntentClassifier | None = None,
        thresholds: DetectorThresholds | None = None,
        scoring_config: RiskScoringConfig | None = None,
        llm_client: LLMClient | None = None,
        reference_now: datetime | None = None,
    ) -> None:
        self._provider: FraudDataProvider = data_provider or GatewayFraudDataProvider(
            permission_engine=permission_engine
        )
        self._classifier = classifier or FraudIntentClassifier(llm_client=llm_client)
        self._detector = AnomalyDetector(thresholds=thresholds)
        self._scorer = RiskScorer(config=scoring_config)
        self._reference_now = reference_now

    @property
    def agent_name(self) -> str:
        return AgentName.SHERLOCK.value

    async def execute(
        self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
    ) -> SubAgentResponse:
        """SubAgentAdapter entry point invoked by NEXUS ExecutionManager."""
        start = time.perf_counter()

        if agent_ctx.agent != AgentName.SHERLOCK:
            return SubAgentResponse(
                agent_name=AgentName.SHERLOCK,
                execution_status="failed",
                limitations=["Invalid AgentExecutionContext: expected 'sherlock'."],
                is_mock=self._provider.is_mock,
            )

        if task.identity is None:
            return SubAgentResponse(
                agent_name=AgentName.SHERLOCK,
                execution_status="failed",
                limitations=["Missing trusted IdentityContext for SHERLOCK investigation."],
                is_mock=self._provider.is_mock,
            )

        if task.customer_id is None:
            duration_ms = round((time.perf_counter() - start) * 1000, 3)
            return SubAgentResponse(
                agent_name=AgentName.SHERLOCK,
                execution_status="skipped",
                findings=[],
                evidence_references=[],
                metrics={},
                recommendations=[
                    "Provide an authorized customer_id to run transaction anomaly investigation."
                ],
                confidence=0.0,
                limitations=[
                    "No customer_id was provided; SHERLOCK cannot retrieve customer-scoped "
                    "records without an authorized customer_id."
                ],
                execution_duration_ms=duration_ms,
                is_mock=self._provider.is_mock,
                invoked_tools=[],
                successful_tool_count=0,
                failed_tool_count=0,
                skip_or_block_reason="missing_customer_id",
            )

        try:
            inv = await self.investigate(
                identity=task.identity,
                agent_ctx=agent_ctx,
                query=task.objective,
                customer_id=task.customer_id,
                scoped_customer_ids=task.scoped_customer_ids,
            )
        except AuthorizationError as exc:
            duration_ms = round((time.perf_counter() - start) * 1000, 3)
            return SubAgentResponse(
                agent_name=AgentName.SHERLOCK,
                execution_status="blocked",
                limitations=[f"{exc.error_code}: {exc.message}"],
                execution_duration_ms=duration_ms,
                is_mock=self._provider.is_mock,
                skip_or_block_reason=exc.error_code,
            )

        duration_ms = round((time.perf_counter() - start) * 1000, 3)
        findings = [
            (
                f"[{ind.severity.upper()} INDICATOR] {ind.description} "
                "(requires human verification; not proof of fraud)"
            )
            for ind in inv.indicators
        ]
        if not findings:
            tier_val = inv.risk_assessment.risk_tier.value
            findings = [
                f"No anomaly indicators triggered (risk_tier={tier_val}); "
                "absence of indicators is not a guarantee against fraud."
            ]

        metrics_map: dict[str, float | int | str] = {
            "risk_score": str(inv.risk_assessment.risk_score),
            "risk_tier": inv.risk_assessment.risk_tier.value,
            "risk_level": inv.risk_level.value,
            "indicator_count": inv.risk_assessment.indicator_count,
            "multi_indicator_correlation": str(inv.risk_assessment.multi_indicator_correlation),
        }
        structured_payload = {
            "investigation_id": inv.investigation_id,
            "customer_id": inv.customer_id,
            "transaction_id": inv.transaction_id,
            "alert_id": inv.alert_id,
            "merchant_details": inv.merchant_details,
            "suspicious_indicators": [ind.model_dump(mode="json") for ind in inv.indicators],
            "supporting_evidence": inv.evidence_references,
            "risk_level": inv.risk_level.value,
            "risk_score": str(inv.risk_assessment.risk_score),
            "investigation_summary": inv.investigation_summary,
            "recommended_next_steps": inv.recommendations,
            "data_source": inv.data_source,
            "execution_status": "success" if inv.status == "success" else "failed",
        }
        return SubAgentResponse(
            agent_name=AgentName.SHERLOCK,
            execution_status="success" if inv.status == "success" else "failed",
            findings=findings,
            evidence_references=inv.evidence_references,
            metrics=metrics_map,
            recommendations=inv.recommendations,
            confidence=inv.confidence,
            limitations=inv.limitations,
            execution_duration_ms=duration_ms,
            is_mock=inv.is_mock,
            invoked_tools=["get_transaction_history", "get_fraud_alerts"],
            successful_tool_count=2 if inv.status == "success" else 0,
            failed_tool_count=0 if inv.status == "success" else 1,
            structured_payload=structured_payload,
        )

    async def investigate(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        query: str,
        customer_id: str | UUID,
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
        recent_days: int = 30,
    ) -> SherlockInvestigationResponse:
        """Perform deterministic anomaly detection and investigative risk scoring."""
        if agent_ctx.agent != AgentName.SHERLOCK:
            raise AuthorizationError(
                "Invalid agent execution context for SHERLOCK.",
                error_code="invalid_agent_context",
            )

        intent = await self._classifier.classify(query)
        now = self._reference_now or datetime.now(UTC)
        baseline_cutoff = now - timedelta(days=recent_days)

        raw_txs = await self._provider.fetch_transactions(
            identity=identity,
            agent_ctx=agent_ctx,
            customer_ids=(customer_id,),
            scoped_customer_ids=scoped_customer_ids,
        )
        raw_alerts = await self._provider.fetch_fraud_alerts(
            identity=identity,
            agent_ctx=agent_ctx,
            customer_ids=(customer_id,),
            scoped_customer_ids=scoped_customer_ids,
        )

        limitations: list[str] = []
        if self._provider.is_mock:
            limitations.append(
                f"Using synthetic fraud fixtures (data_source='{self._provider.data_source}')."
            )

        duplicate_signals: list[DetectedSignal] = []
        validated_txs, primary_currency, norm_limits = self._detector.normalize_transactions(
            raw_txs,
            duplicate_signals_out=duplicate_signals,
            data_source=self._provider.data_source,
        )
        limitations.extend(norm_limits)

        signals, det_limits = self._detector.detect(
            transactions=validated_txs,
            alerts=raw_alerts,
            baseline_cutoff=baseline_cutoff,
            data_source=self._provider.data_source,
            duplicate_signals=duplicate_signals,
        )
        limitations.extend(det_limits)

        indicators, risk_assessment = self._scorer.score(signals)
        if not validated_txs and not raw_alerts:
            risk_assessment = RiskAssessment(
                risk_score=Decimal("0.00"),
                risk_tier=RiskTier.LOW,
                indicator_count=0,
                multi_indicator_correlation=False,
                score_breakdown={},
            )

        evidence_refs: list[str] = []
        related_tx_ids: list[str] = []
        seen_refs: set[str] = set()
        seen_txs: set[str] = set()
        for sig in signals:
            for ref in sig.evidence_refs:
                if ref not in seen_refs:
                    seen_refs.add(ref)
                    evidence_refs.append(ref)
            for tid in sig.related_tx_ids:
                if tid not in seen_txs:
                    seen_txs.add(tid)
                    related_tx_ids.append(tid)

        recommendations = self._build_recommendations(risk_assessment, bool(validated_txs))
        confidence = 0.0
        if validated_txs or raw_alerts:
            confidence = 0.82 if not self._provider.is_mock else 0.76

        exec_meta: dict[str, Any] = {
            "scope": agent_ctx.effective_scope.value,
            "transactions_analyzed": len(validated_txs),
            "alerts_analyzed": len(raw_alerts),
            "recent_days_window": recent_days,
        }

        merchant_agg: dict[str, dict[str, Any]] = {}
        for tx in validated_txs:
            m_id = tx.merchant_id
            bucket = merchant_agg.setdefault(
                m_id,
                {
                    "merchant_id": m_id,
                    "category": tx.category,
                    "transaction_count": 0,
                    "total_amount": Decimal("0.00"),
                },
            )
            bucket["transaction_count"] += 1
            bucket["total_amount"] += tx.amount
        merchant_details = [
            {
                "merchant_id": item["merchant_id"],
                "category": item["category"],
                "transaction_count": item["transaction_count"],
                "total_amount": str(item["total_amount"]),
            }
            for item in merchant_agg.values()
        ]

        risk_level = self._map_risk_level(risk_assessment)
        alert_id = (
            str(raw_alerts[0]["alert_id"])
            if raw_alerts and raw_alerts[0].get("alert_id")
            else None
        )
        primary_tx_id = related_tx_ids[0] if related_tx_ids else None
        summary = (
            f"Evaluated {len(validated_txs)} transaction(s) and {len(raw_alerts)} alert(s) "
            f"for customer {customer_id}. Detected {len(indicators)} indicator(s) "
            f"(risk_level={risk_level.value}, score={risk_assessment.risk_score}). "
            "Human review is required before any fraud determination."
        )

        return SherlockInvestigationResponse(
            status="success",
            intent=intent,
            customer_scope=agent_ctx.effective_scope.value,
            currency=primary_currency or "UNKNOWN",
            investigation_id=f"inv-{uuid4().hex[:12]}",
            customer_id=str(customer_id),
            transaction_id=primary_tx_id,
            alert_id=alert_id,
            merchant_details=merchant_details,
            risk_level=risk_level,
            investigation_summary=summary,
            indicators=indicators,
            risk_assessment=risk_assessment,
            related_transaction_ids=related_tx_ids,
            evidence_references=evidence_refs,
            recommendations=recommendations,
            confidence=confidence,
            limitations=limitations,
            data_source=self._provider.data_source,
            is_mock=self._provider.is_mock,
            execution_metadata=exec_meta,
        )

    @staticmethod
    def _map_risk_level(risk_assessment: RiskAssessment) -> InvestigationRiskLevel:
        if risk_assessment.risk_tier == RiskTier.HIGH:
            if risk_assessment.risk_score >= Decimal("85"):
                return InvestigationRiskLevel.CRITICAL
            return InvestigationRiskLevel.HIGH
        if risk_assessment.risk_tier == RiskTier.ELEVATED:
            return InvestigationRiskLevel.HIGH
        if risk_assessment.risk_tier == RiskTier.MODERATE:
            return InvestigationRiskLevel.MEDIUM
        return InvestigationRiskLevel.LOW

    def _build_recommendations(self, risk_assessment: RiskAssessment, has_txs: bool) -> list[str]:
        if not has_txs and risk_assessment.indicator_count == 0:
            return [
                "Collect authorized transaction history before drawing investigative conclusions."
            ]
        if risk_assessment.risk_tier in {RiskTier.HIGH, RiskTier.ELEVATED}:
            return [
                (
                    "Recommend manual fraud analyst review of flagged indicators "
                    "and evidence references."
                ),
                (
                    "Verify recent merchant activity with customer via approved "
                    "out-of-band channel before any consequential action."
                ),
            ]
        if risk_assessment.risk_tier == RiskTier.MODERATE:
            return ["Monitor account for additional correlated indicators; manual review optional."]
        return ["No elevated indicators detected; continue standard monitoring."]
