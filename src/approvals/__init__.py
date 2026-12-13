"""Human-in-the-loop (HITL) approval queue, action catalog, and policy gates (Phase 8)."""

from src.approvals.catalog import (
    ALLOWLISTED_ACTION_CATALOG,
    RESTRICTED_ACTION_DENYLIST,
    ActionCatalogEntry,
    ActionType,
    ExecutionMode,
    ResourceType,
    RestrictedActionCategory,
    RestrictedActionEntry,
    RiskTier,
    get_action_catalog_entry,
    get_default_approval_ttl,
    is_restricted_action,
)
from src.approvals.engine import ApprovalEngineError, HumanInTheLoopApprovalEngine
from src.approvals.repository import ApprovalRepository, InMemoryApprovalRepository
from src.approvals.risk_policy_evaluator import (
    DeterministicRiskPolicyEvaluator,
    PolicyEvaluationRequest,
    PolicyEvaluationResult,
    PolicyEvaluationStatus,
    PolicyReason,
)
from src.approvals.schemas import (
    ApprovalDecision,
    ApprovalMetadata,
    ApprovalRequest,
    ApprovalStatus,
    compute_canonical_payload_hash,
)

__all__ = [
    "ALLOWLISTED_ACTION_CATALOG",
    "RESTRICTED_ACTION_DENYLIST",
    "ActionCatalogEntry",
    "ActionType",
    "ApprovalDecision",
    "ApprovalEngineError",
    "ApprovalMetadata",
    "ApprovalRepository",
    "ApprovalRequest",
    "ApprovalStatus",
    "DeterministicRiskPolicyEvaluator",
    "ExecutionMode",
    "HumanInTheLoopApprovalEngine",
    "InMemoryApprovalRepository",
    "PolicyEvaluationRequest",
    "PolicyEvaluationResult",
    "PolicyEvaluationStatus",
    "PolicyReason",
    "ResourceType",
    "RestrictedActionCategory",
    "RestrictedActionEntry",
    "RiskTier",
    "compute_canonical_payload_hash",
    "get_action_catalog_entry",
    "get_default_approval_ttl",
    "is_restricted_action",
]
