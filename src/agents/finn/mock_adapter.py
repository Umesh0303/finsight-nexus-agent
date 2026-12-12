"""Deterministic mock adapter for FINN (Phase 3 orchestration testing only)."""

import time

from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName


class MockFinnAdapter:
    """Mock FINN adapter returning deterministic synthetic financial intelligence."""

    @property
    def agent_name(self) -> str:
        return AgentName.FINN.value

    async def execute(
        self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
    ) -> SubAgentResponse:
        start = time.perf_counter()
        scope_label = agent_ctx.effective_scope.value
        duration_ms = round((time.perf_counter() - start) * 1000, 3)
        return SubAgentResponse(
            agent_name=AgentName.FINN,
            execution_status="success",
            findings=[
                (
                    f"[MOCK] Financial summary prepared within '{scope_label}' "
                    f"for task {task.task_id}."
                ),
                (
                    "[MOCK] Synthetic cashflow shows stable recurring inflows and "
                    "moderate discretionary spend."
                ),
            ],
            evidence_references=[
                "mock://finn/accounts/summary",
                "mock://finn/transactions/period-comparison",
            ],
            metrics={"mock_net_cashflow": 1450.0, "mock_spend_change_pct": -4.2},
            recommendations=[
                "[MOCK] Review discretionary category trends in next reporting cycle."
            ],
            confidence=0.82,
            limitations=[
                "Mock FINN adapter response: no live Supabase financial data was queried."
            ],
            execution_duration_ms=duration_ms,
            is_mock=True,
        )
