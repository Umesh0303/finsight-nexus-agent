"""Sub-agent execution interface for NEXUS orchestration."""

from typing import Protocol

from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
from src.permissions.models import AgentExecutionContext


class SubAgentAdapter(Protocol):
    """Contract implemented by FINN, SHERLOCK, and ATLAS adapters."""

    @property
    def agent_name(self) -> str: ...

    async def execute(
        self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
    ) -> SubAgentResponse: ...
