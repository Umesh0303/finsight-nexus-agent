"""Typed models for the centralized Permission & Identity Control Layer."""

from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.identity.models import DataScope
from src.schemas.tasks import AgentName


class ToolOperation(StrEnum):
    """Approved read/analytical operations (no arbitrary SQL or mutations)."""

    READ = "read"
    ANALYZE = "analyze"
    INVESTIGATE = "investigate"
    AGGREGATE = "aggregate"


class AgentExecutionContext(BaseModel):
    """Trusted server-side agent identity injected by orchestration/API runtime.

    Never constructed from browser headers, request bodies, or LLM output.
    """

    model_config = ConfigDict(frozen=True)

    agent: AgentName
    effective_scope: DataScope
    issued_by: Literal["api_gateway", "nexus_orchestrator"]


class CustomerDataRequest(BaseModel):
    """Validated data access request submitted by an agent to the PermissionEngine."""

    model_config = ConfigDict(frozen=True)

    tool_name: str = Field(..., min_length=1, max_length=100)
    operation: ToolOperation
    customer_ids: tuple[str | UUID, ...] = ()
    requested_fields: tuple[str, ...] = Field(..., min_length=1)
    purpose: str = Field(..., min_length=3, max_length=300)
    # Trusted server-resolved case/task scope; never accept this from client input.
    scoped_customer_ids: tuple[str | UUID, ...] | None = None


class PermissionDecision(BaseModel):
    """Authorization decision produced by the PermissionEngine."""

    model_config = ConfigDict(frozen=True)

    allowed: bool
    reason_code: str
    effective_scope: DataScope
    permitted_fields: tuple[str, ...] = ()
    masked_fields: tuple[str, ...] = ()
