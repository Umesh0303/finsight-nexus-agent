"""Mock-only allowlisted action adapters for Phase 8 Step 6."""

from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from src.approvals.catalog import ActionType, ExecutionMode, is_restricted_action
from src.execution.schemas import ActionExecutionRequest


class MockAdapterResult(BaseModel):
    """Structured output returned by a Phase 8 mock action adapter."""

    model_config = ConfigDict(frozen=True)

    adapter_name: str
    action_type: ActionType
    target_resource_id: str
    artifact_id: str
    output_data: dict[str, Any] = Field(default_factory=dict)
    is_mock: bool = True
    execution_mode: ExecutionMode = ExecutionMode.MOCK_ADAPTER


class ActionAdapter(Protocol):
    """Execution adapter protocol for allowlisted Phase 8 actions."""

    async def execute(self, request: ActionExecutionRequest) -> MockAdapterResult: ...


class MockActionAdapter:
    """Deterministic mock-only adapter supporting only the five allowlisted actions."""

    async def execute(self, request: ActionExecutionRequest) -> MockAdapterResult:
        if not request.is_mock or request.execution_mode != ExecutionMode.MOCK_ADAPTER:
            raise ValueError("MockActionAdapter only accepts mock-mode requests.")
        if is_restricted_action(request.action_type.value):
            raise ValueError(f"Restricted action '{request.action_type.value}' is prohibited.")

        artifact_id = f"mock-{request.action_type.value}-{uuid4().hex[:12]}"
        output_by_action: dict[ActionType, dict[str, Any]] = {
            ActionType.GENERATE_FINANCIAL_REPORT: {
                "report_id": artifact_id,
                "status": "generated",
                "parameters": request.proposed_parameters,
            },
            ActionType.GENERATE_BUSINESS_REPORT: {
                "report_id": artifact_id,
                "status": "generated",
                "parameters": request.proposed_parameters,
            },
            ActionType.FLAG_TRANSACTION_FOR_REVIEW: {
                "flag_id": artifact_id,
                "transaction_id": request.target_resource_id,
                "review_flagged": True,
            },
            ActionType.CREATE_FRAUD_CASE: {
                "case_id": artifact_id,
                "case_status": "open",
                "correlation_id": request.correlation_id,
            },
            ActionType.ESCALATE_ACCOUNT_REVIEW: {
                "escalation_id": artifact_id,
                "account_id": request.target_resource_id,
                "escalation_status": "open",
            },
        }
        return MockAdapterResult(
            adapter_name="mock_action_adapter",
            action_type=request.action_type,
            target_resource_id=request.target_resource_id,
            artifact_id=artifact_id,
            output_data=output_by_action[request.action_type],
            is_mock=True,
            execution_mode=ExecutionMode.MOCK_ADAPTER,
        )


class AllowlistedAdapterRegistry:
    """Registry restricting execution exclusively to the five allowlisted mock actions."""

    def __init__(self, adapter: ActionAdapter | None = None) -> None:
        resolved = adapter or MockActionAdapter()
        self._adapters: dict[ActionType, ActionAdapter] = {
            action_type: resolved for action_type in ActionType
        }

    def get_adapter(self, action_type: ActionType) -> ActionAdapter:
        if is_restricted_action(action_type.value) or action_type not in self._adapters:
            raise ValueError(f"Action '{action_type}' is not allowlisted for execution.")
        return self._adapters[action_type]
