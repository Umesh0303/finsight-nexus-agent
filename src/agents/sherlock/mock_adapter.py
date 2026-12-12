"""Deterministic mock adapter for SHERLOCK (Phase 3 orchestration testing only)."""

import time

from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName


class MockSherlockAdapter:
    """Mock SHERLOCK adapter returning synthetic fraud indicators (never proof)."""

    @property
    def agent_name(self) -> str:
        return AgentName.SHERLOCK.value

    async def execute(
        self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
    ) -> SubAgentResponse:
        start = time.perf_counter()
        scope_label = agent_ctx.effective_scope.value
        duration_ms = round((time.perf_counter() - start) * 1000, 3)
        return SubAgentResponse(
            agent_name=AgentName.SHERLOCK,
            execution_status="success",
            findings=[
                f"[MOCK] Anomaly scan completed within '{scope_label}' for task {task.task_id}.",
                (
                    "[MOCK] Detected 1 synthetic velocity indicator; requires human "
                    "analyst review (not proof of fraud)."
                ),
            ],
            evidence_references=[
                "mock://sherlock/alerts/velocity-indicator-01",
            ],
            metrics={"mock_anomaly_score": 0.64, "mock_flagged_events": 1},
            recommendations=[
                (
                    "[MOCK] Recommend analyst review of velocity indicator; "
                    "no automated account restriction."
                )
            ],
            confidence=0.75,
            limitations=[
                "Mock SHERLOCK adapter response: indicators are synthetic and not proof of fraud."
            ],
            execution_duration_ms=duration_ms,
            is_mock=True,
        )
