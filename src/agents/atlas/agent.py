"""ATLAS Business Intelligence & Analytics Agent implementation."""

import time
from typing import Any

from src.agents.atlas.analyzers import AtlasBusinessAnalyzer
from src.agents.atlas.classifier import BusinessIntentClassifier
from src.agents.atlas.data_provider import (
    BusinessDataProvider,
    GatewayAtlasDataProvider,
)
from src.agents.atlas.schemas import (
    AtlasAnalysisResponse,
    BusinessFinding,
    BusinessIntent,
)
from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
from src.api.exceptions import AuthorizationError
from src.identity.models import IdentityContext
from src.integrations.interfaces import LLMClient
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName


class AtlasAgent:
    """Business Intelligence & Analytics Agent (read-only, aggregate-safe)."""

    def __init__(
        self,
        *,
        permission_engine: PermissionEngine,
        data_provider: BusinessDataProvider | None = None,
        classifier: BusinessIntentClassifier | None = None,
        llm_client: LLMClient | None = None,
    ) -> None:
        self._provider: BusinessDataProvider = data_provider or GatewayAtlasDataProvider(
            permission_engine=permission_engine
        )
        self._classifier = classifier or BusinessIntentClassifier(llm_client=llm_client)
        self._analyzer = AtlasBusinessAnalyzer()

    @property
    def agent_name(self) -> str:
        return AgentName.ATLAS.value

    async def execute(
        self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
    ) -> SubAgentResponse:
        """SubAgentAdapter entry point invoked by NEXUS ExecutionManager."""
        start = time.perf_counter()

        if agent_ctx.agent != AgentName.ATLAS:
            return SubAgentResponse(
                agent_name=AgentName.ATLAS,
                execution_status="failed",
                limitations=["Invalid AgentExecutionContext: expected 'atlas'."],
                is_mock=self._provider.is_mock,
            )

        if task.identity is None:
            return SubAgentResponse(
                agent_name=AgentName.ATLAS,
                execution_status="failed",
                limitations=["Missing trusted IdentityContext for ATLAS analytics."],
                is_mock=self._provider.is_mock,
            )

        try:
            raw_filters = task.upstream_context.get("filters")
            filters = raw_filters if isinstance(raw_filters, dict) else None
            analysis = await self.analyze(
                identity=task.identity,
                agent_ctx=agent_ctx,
                query=task.objective,
                filters=filters,
            )
        except AuthorizationError as exc:
            duration_ms = round((time.perf_counter() - start) * 1000, 3)
            return SubAgentResponse(
                agent_name=AgentName.ATLAS,
                execution_status="blocked",
                limitations=[exc.message],
                execution_duration_ms=duration_ms,
                is_mock=self._provider.is_mock,
                skip_or_block_reason=exc.error_code,
            )

        duration_ms = round((time.perf_counter() - start) * 1000, 3)
        metrics_map: dict[str, float | int | str] = {m.name: m.value for m in analysis.metrics}
        return SubAgentResponse(
            agent_name=AgentName.ATLAS,
            execution_status="success" if analysis.status == "success" else "failed",
            findings=[f"{f.title}: {f.summary}" for f in analysis.findings],
            evidence_references=analysis.evidence_references,
            metrics=metrics_map,
            recommendations=analysis.recommendations,
            confidence=analysis.confidence,
            limitations=analysis.limitations,
            execution_duration_ms=duration_ms,
            is_mock=analysis.is_mock,
            invoked_tools=["get_merchant_analytics", "get_customer_segmentation"],
            successful_tool_count=2 if analysis.status == "success" else 0,
            failed_tool_count=0 if analysis.status == "success" else 1,
            structured_payload=(
                analysis.dashboard.model_dump(mode="json")
                if analysis.dashboard is not None
                else None
            ),
        )

    async def analyze(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        query: str,
        currency: str = "USD",
        period_label: str = "current_period",
        filters: dict[str, Any] | None = None,
    ) -> AtlasAnalysisResponse:
        """Perform deterministic merchant & segmentation business analytics."""
        if agent_ctx.agent != AgentName.ATLAS:
            raise AuthorizationError(
                "Invalid agent execution context for ATLAS.",
                error_code="invalid_agent_context",
            )

        intent = await self._classifier.classify(query)
        raw_merchants = await self._provider.fetch_merchant_analytics(
            identity=identity, agent_ctx=agent_ctx
        )
        raw_segments = await self._provider.fetch_customer_segmentation(
            identity=identity, agent_ctx=agent_ctx
        )

        limitations: list[str] = []
        if self._provider.is_mock:
            limitations.append(
                f"Using synthetic business fixtures (data_source='{self._provider.data_source}')."
            )

        rankings, metrics, merch_limits = self._analyzer.analyze_merchant_rollups(
            raw_merchants, currency=currency, period_label=period_label
        )
        limitations.extend(merch_limits)

        segments, seg_limits = self._analyzer.analyze_segments(raw_segments, currency=currency)
        limitations.extend(seg_limits)

        if (
            intent
            in {
                BusinessIntent.TRANSACTION_SUCCESS_RATE,
                BusinessIntent.SETTLEMENT_ANALYSIS,
                BusinessIntent.BUSINESS_TRENDS,
                BusinessIntent.REVENUE_ANALYSIS,
            }
            and rankings
            and all(m.settled_revenue is None for m in rankings)
        ):
            limitations.append(
                f"Requested intent '{intent.value}' requires transaction-status or multi-period "
                "data not provided by aggregate merchant rollups; returning available gross "
                "volume metrics only."
            )

        findings: list[BusinessFinding] = []
        evidence_refs: list[str] = []
        recommendations: list[str] = []

        if rankings:
            top = rankings[0]
            merch_ref = f"atlas://{self._provider.data_source}/merchants/{len(rankings)}"
            evidence_refs.append(merch_ref)
            findings.append(
                BusinessFinding(
                    title="Top Merchant Performance",
                    summary=(
                        f"Analyzed {len(rankings)} merchant(s). Top merchant is "
                        f"'{top.merchant_name}' ({top.category}) with {currency} "
                        f"{top.gross_volume} volume across {top.transaction_count} transactions."
                    ),
                    evidence_ref=merch_ref,
                )
            )
            recommendations.append(
                f"Review growth drivers for top-performing merchant '{top.merchant_name}'."
            )
        else:
            limitations.append("No authorized merchant analytics records were available.")

        if segments:
            seg_ref = f"atlas://{self._provider.data_source}/segments/{len(segments)}"
            evidence_refs.append(seg_ref)
            largest = segments[0]
            findings.append(
                BusinessFinding(
                    title="Customer Segmentation Overview",
                    summary=(
                        f"Analyzed {len(segments)} customer segment(s). Largest segment is "
                        f"'{largest.segment_name}' with {largest.customer_count} customers "
                        f"(avg spend {currency} {largest.avg_spend})."
                    ),
                    evidence_ref=seg_ref,
                )
            )
        else:
            limitations.append("No authorized customer segmentation records were available.")

        confidence = 0.0
        if findings:
            confidence = 0.86 if not self._provider.is_mock else 0.80

        exec_meta: dict[str, Any] = {
            "scope": agent_ctx.effective_scope.value,
            "merchant_count": len(rankings),
            "segment_count": len(segments),
        }

        dashboard = self._analyzer.build_dashboard(
            rankings=rankings,
            segments=segments,
            metrics=metrics,
            currency=currency,
            period_label=period_label,
            data_source=self._provider.data_source,
            is_mock=self._provider.is_mock,
            filters=filters,
        )

        return AtlasAnalysisResponse(
            status="success",
            intent=intent,
            customer_scope=agent_ctx.effective_scope.value,
            period_label=period_label,
            currency=currency,
            merchant_rankings=rankings,
            customer_segments=segments,
            findings=findings,
            metrics=metrics,
            evidence_references=evidence_refs,
            recommendations=recommendations,
            confidence=confidence,
            limitations=limitations,
            data_source=self._provider.data_source,
            is_mock=self._provider.is_mock,
            execution_metadata=exec_meta,
            dashboard=dashboard,
        )
