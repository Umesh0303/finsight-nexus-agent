"""Idempotent action execution and post-action verification (Phase 8)."""

from src.execution.adapters import (
    ActionAdapter,
    AllowlistedAdapterRegistry,
    MockActionAdapter,
    MockAdapterResult,
)
from src.execution.repository import ExecutionRepository, InMemoryExecutionRepository
from src.execution.schemas import (
    ActionExecutionRequest,
    ActionProposal,
    ExecutionOutcome,
    ExecutionStatus,
    VerificationResult,
    VerificationStatus,
)

__all__ = [
    "ActionAdapter",
    "ActionExecutionRequest",
    "ActionProposal",
    "AllowlistedAdapterRegistry",
    "ExecutionOutcome",
    "ExecutionRepository",
    "ExecutionStatus",
    "InMemoryExecutionRepository",
    "MockActionAdapter",
    "MockAdapterResult",
    "VerificationResult",
    "VerificationStatus",
]
