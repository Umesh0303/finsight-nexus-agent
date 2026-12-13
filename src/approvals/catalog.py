"""Centralized Phase 8 action catalog and restricted action denylist.

Defines the authoritative allowlist of five mock-executable Phase 8 actions
and the explicit denylist of nine permanently prohibited action categories.
"""

from collections.abc import Mapping
from datetime import timedelta
from enum import StrEnum
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict

from src.identity.models import DashboardRole, DataScope
from src.schemas.tasks import AgentName


class ActionType(StrEnum):
    """Allowlisted Phase 8 action types (Tier 1 and Tier 2 only)."""

    # Tier 1 — Reversible low-risk reporting actions
    GENERATE_FINANCIAL_REPORT = "generate_financial_report"
    GENERATE_BUSINESS_REPORT = "generate_business_report"

    # Tier 2 — Sensitive operational triage & escalation actions
    FLAG_TRANSACTION_FOR_REVIEW = "flag_transaction_for_review"
    CREATE_FRAUD_CASE = "create_fraud_case"
    ESCALATE_ACCOUNT_REVIEW = "escalate_account_review"


class RestrictedActionCategory(StrEnum):
    """Permanently prohibited action categories (Tier 3 — hard lockout)."""

    ACCOUNT_FREEZE_UNFREEZE = "account_freeze_unfreeze"
    TRANSACTION_REVERSAL = "transaction_reversal"
    MONEY_TRANSFER = "money_transfer"
    PAYMENT_AUTHORIZATION = "payment_authorization"
    OWNERSHIP_CHANGE = "ownership_change"
    BALANCE_MODIFICATION = "balance_modification"
    RECORD_DELETION = "record_deletion"
    PERMISSION_CHANGE = "permission_change"
    ARBITRARY_SQL_EXECUTION = "arbitrary_sql_execution"


class RiskTier(StrEnum):
    """Risk classification for Phase 8 actions."""

    TIER_1_LOW = "tier_1_low"
    TIER_2_SENSITIVE = "tier_2_sensitive"
    TIER_3_RESTRICTED = "tier_3_restricted"


class ResourceType(StrEnum):
    """Target resource types for allowlisted Phase 8 actions."""

    FINANCIAL_REPORT = "financial_report"
    BUSINESS_REPORT = "business_report"
    TRANSACTION = "transaction"
    FRAUD_CASE = "fraud_case"
    ACCOUNT = "account"


class ExecutionMode(StrEnum):
    """Adapter execution mode distinguishing mock vs future production execution."""

    MOCK_ADAPTER = "mock_adapter"
    PRODUCTION_ADAPTER = "production_adapter"


class ActionCatalogEntry(BaseModel):
    """Immutable metadata and policy definition for an allowlisted action."""

    model_config = ConfigDict(frozen=True)

    action_type: ActionType
    risk_tier: RiskTier
    description: str
    permitted_roles: frozenset[DashboardRole]
    permitted_scopes: frozenset[DataScope]
    source_agents: frozenset[AgentName]
    required_approval: bool = True
    self_approval_permitted: bool = False
    default_ttl_hours: int
    required_resource_type: ResourceType
    mock_executable: bool = True
    default_execution_mode: ExecutionMode = ExecutionMode.MOCK_ADAPTER


class RestrictedActionEntry(BaseModel):
    """Immutable definition for a permanently prohibited action category."""

    model_config = ConfigDict(frozen=True)

    category: RestrictedActionCategory
    risk_tier: RiskTier = RiskTier.TIER_3_RESTRICTED
    description: str
    prohibited_for_all_roles: bool = True
    allow_human_override: bool = False
    executable: bool = False
    rationale: str


ALLOWLISTED_ACTION_CATALOG: Mapping[ActionType, ActionCatalogEntry] = MappingProxyType(
    {
    ActionType.GENERATE_FINANCIAL_REPORT: ActionCatalogEntry(
        action_type=ActionType.GENERATE_FINANCIAL_REPORT,
        risk_tier=RiskTier.TIER_1_LOW,
        description="Generate a structured customer or portfolio financial summary report.",
        permitted_roles=frozenset(
            {
                DashboardRole.ADMIN,
                DashboardRole.RISK_ANALYST,
                DashboardRole.BUSINESS_ANALYST,
            }
        ),
        permitted_scopes=frozenset(
            {
                DataScope.ADMIN_SCOPE,
                DataScope.RISK_SCOPE,
                DataScope.BUSINESS_SCOPE,
            }
        ),
        source_agents=frozenset({AgentName.FINN, AgentName.NEXUS}),
        required_approval=True,
        self_approval_permitted=False,
        default_ttl_hours=24,
        required_resource_type=ResourceType.FINANCIAL_REPORT,
        mock_executable=True,
        default_execution_mode=ExecutionMode.MOCK_ADAPTER,
    ),
    ActionType.GENERATE_BUSINESS_REPORT: ActionCatalogEntry(
        action_type=ActionType.GENERATE_BUSINESS_REPORT,
        risk_tier=RiskTier.TIER_1_LOW,
        description="Generate a merchant performance and customer segmentation BI report.",
        permitted_roles=frozenset(
            {
                DashboardRole.ADMIN,
                DashboardRole.BUSINESS_ANALYST,
            }
        ),
        permitted_scopes=frozenset(
            {
                DataScope.ADMIN_SCOPE,
                DataScope.BUSINESS_SCOPE,
            }
        ),
        source_agents=frozenset({AgentName.ATLAS, AgentName.NEXUS}),
        required_approval=True,
        self_approval_permitted=False,
        default_ttl_hours=24,
        required_resource_type=ResourceType.BUSINESS_REPORT,
        mock_executable=True,
        default_execution_mode=ExecutionMode.MOCK_ADAPTER,
    ),
    ActionType.FLAG_TRANSACTION_FOR_REVIEW: ActionCatalogEntry(
        action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
        risk_tier=RiskTier.TIER_2_SENSITIVE,
        description="Attach a manual investigation review flag to a target transaction.",
        permitted_roles=frozenset(
            {
                DashboardRole.ADMIN,
                DashboardRole.RISK_ANALYST,
            }
        ),
        permitted_scopes=frozenset(
            {
                DataScope.ADMIN_SCOPE,
                DataScope.RISK_SCOPE,
            }
        ),
        source_agents=frozenset({AgentName.SHERLOCK, AgentName.NEXUS}),
        required_approval=True,
        self_approval_permitted=False,
        default_ttl_hours=12,
        required_resource_type=ResourceType.TRANSACTION,
        mock_executable=True,
        default_execution_mode=ExecutionMode.MOCK_ADAPTER,
    ),
    ActionType.CREATE_FRAUD_CASE: ActionCatalogEntry(
        action_type=ActionType.CREATE_FRAUD_CASE,
        risk_tier=RiskTier.TIER_2_SENSITIVE,
        description="Open a formal fraud investigation case backed by SHERLOCK evidence.",
        permitted_roles=frozenset(
            {
                DashboardRole.ADMIN,
                DashboardRole.RISK_ANALYST,
            }
        ),
        permitted_scopes=frozenset(
            {
                DataScope.ADMIN_SCOPE,
                DataScope.RISK_SCOPE,
            }
        ),
        source_agents=frozenset({AgentName.SHERLOCK, AgentName.NEXUS}),
        required_approval=True,
        self_approval_permitted=False,
        default_ttl_hours=12,
        required_resource_type=ResourceType.FRAUD_CASE,
        mock_executable=True,
        default_execution_mode=ExecutionMode.MOCK_ADAPTER,
    ),
    ActionType.ESCALATE_ACCOUNT_REVIEW: ActionCatalogEntry(
        action_type=ActionType.ESCALATE_ACCOUNT_REVIEW,
        risk_tier=RiskTier.TIER_2_SENSITIVE,
        description="Escalate an account to senior risk review without freezing or blocking it.",
        permitted_roles=frozenset(
            {
                DashboardRole.ADMIN,
                DashboardRole.RISK_ANALYST,
            }
        ),
        permitted_scopes=frozenset(
            {
                DataScope.ADMIN_SCOPE,
                DataScope.RISK_SCOPE,
            }
        ),
        source_agents=frozenset({AgentName.SHERLOCK, AgentName.FINN, AgentName.NEXUS}),
        required_approval=True,
        self_approval_permitted=False,
        default_ttl_hours=4,
        required_resource_type=ResourceType.ACCOUNT,
        mock_executable=True,
        default_execution_mode=ExecutionMode.MOCK_ADAPTER,
    ),
}
)


RESTRICTED_ACTION_DENYLIST: Mapping[RestrictedActionCategory, RestrictedActionEntry] = (
    MappingProxyType(
        {
    RestrictedActionCategory.ACCOUNT_FREEZE_UNFREEZE: RestrictedActionEntry(
        category=RestrictedActionCategory.ACCOUNT_FREEZE_UNFREEZE,
        description="Freezing or unfreezing customer accounts.",
        rationale=(
            "Direct customer access denial requires core-banking controls outside agent scope."
        ),
    ),
    RestrictedActionCategory.TRANSACTION_REVERSAL: RestrictedActionEntry(
        category=RestrictedActionCategory.TRANSACTION_REVERSAL,
        description="Reversing or charging back settled transactions.",
        rationale="Irreversible financial settlement mutation is prohibited for AI agents.",
    ),
    RestrictedActionCategory.MONEY_TRANSFER: RestrictedActionEntry(
        category=RestrictedActionCategory.MONEY_TRANSFER,
        description="Initiating or scheduling money transfers or disbursements.",
        rationale="Direct funds movement is strictly outside FinSight AI authorization.",
    ),
    RestrictedActionCategory.PAYMENT_AUTHORIZATION: RestrictedActionEntry(
        category=RestrictedActionCategory.PAYMENT_AUTHORIZATION,
        description="Authorizing, capturing, or settling payments.",
        rationale="Direct payment commitment is prohibited for all agent roles.",
    ),
    RestrictedActionCategory.OWNERSHIP_CHANGE: RestrictedActionEntry(
        category=RestrictedActionCategory.OWNERSHIP_CHANGE,
        description="Changing legal or KYC ownership of a customer account.",
        rationale="Account ownership mutation poses high takeover and compliance risk.",
    ),
    RestrictedActionCategory.BALANCE_MODIFICATION: RestrictedActionEntry(
        category=RestrictedActionCategory.BALANCE_MODIFICATION,
        description="Modifying account balances or ledger entries.",
        rationale="Financial ledger balances are immutable to the multi-agent system.",
    ),
    RestrictedActionCategory.RECORD_DELETION: RestrictedActionEntry(
        category=RestrictedActionCategory.RECORD_DELETION,
        description="Deleting financial, transaction, or audit records.",
        rationale="Audit and regulatory retention policies forbid record deletion.",
    ),
    RestrictedActionCategory.PERMISSION_CHANGE: RestrictedActionEntry(
        category=RestrictedActionCategory.PERMISSION_CHANGE,
        description="Changing customer or dashboard user roles, statuses, or permissions.",
        rationale="Privilege escalation prevention; public.profiles is read-only to agents.",
    ),
    RestrictedActionCategory.ARBITRARY_SQL_EXECUTION: RestrictedActionEntry(
        category=RestrictedActionCategory.ARBITRARY_SQL_EXECUTION,
        description="Executing arbitrary SQL queries or dynamic database commands.",
        rationale="Prevents SQL injection and Supabase RLS bypass.",
    ),
}
    )
)


def get_action_catalog_entry(action_type: ActionType) -> ActionCatalogEntry:
    """Return the authoritative catalog entry for an allowlisted action type."""
    return ALLOWLISTED_ACTION_CATALOG[action_type]


def get_default_approval_ttl(action_type: ActionType) -> timedelta:
    """Return the default approval TTL duration for an allowlisted action type."""
    return timedelta(hours=ALLOWLISTED_ACTION_CATALOG[action_type].default_ttl_hours)


def is_restricted_action(action_name: str) -> bool:
    """Return True if action_name matches any permanently restricted category."""
    normalized = action_name.strip().lower()
    return normalized in {cat.value for cat in RestrictedActionCategory}
