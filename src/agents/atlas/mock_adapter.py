"""Deterministic mock adapter for ATLAS (Phase 3 orchestration testing only)."""

import time

from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName


class MockAtlasAdapter:
    """Mock ATLAS adapter returning deterministic synthetic business analytics."""

    @property
    def agent_name(self) -> str:
        return AgentName.ATLAS.value

    async def execute(
        self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
    ) -> SubAgentResponse:
        start = time.perf_counter()
        scope_label = agent_ctx.effective_scope.value
        duration_ms = round((time.perf_counter() - start) * 1000, 3)
        return SubAgentResponse(
            agent_name=AgentName.ATLAS,
            execution_status="success",
            findings=[
                (
                    f"[MOCK] Business intelligence summary generated within "
                    f"'{scope_label}' for task {task.task_id}."
                ),
                (
                    "[MOCK] Synthetic merchant volume increased 6.5% period-over-period "
                    "across top retail categories."
                ),
            ],
            evidence_references=[
                "mock://atlas/merchants/aggregate-volume",
                "mock://atlas/segments/cohort-kpi",
            ],
            metrics={"mock_merchant_volume_growth_pct": 6.5, "mock_active_segments": 4},
            recommendations=[
                "[MOCK] Highlight top-performing merchant categories in management summary."
            ],
            confidence=0.85,
            limitations=["Mock ATLAS adapter response: aggregated metrics are synthetic."],
            execution_duration_ms=duration_ms,
            is_mock=True,
        )
