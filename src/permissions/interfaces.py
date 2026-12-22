"""Permission & Identity Control Layer interfaces (implemented in Phase 2)."""

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from src.identity.interfaces import AuthenticatedUser
from src.schemas.tasks import AgentName


@dataclass(frozen=True, slots=True)
class DataAccessRequest:
    """Structured request submitted by an agent to the Permission & Identity Control Layer."""

    user: AuthenticatedUser
    agent: AgentName
    tool_name: str
    customer_ids: tuple[str | UUID, ...]
    requested_fields: tuple[str, ...]
    scope_hint: str | None = None


class PermissionController(Protocol):
    """Contract for the 10-step fail-closed Permission & Identity Control Layer."""

    async def authorize_and_fetch(self, request: DataAccessRequest) -> dict[str, Any]: ...
