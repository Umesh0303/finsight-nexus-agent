"""Centralized Role-Agent matrix and configurable tool/field-level policies."""

from dataclasses import dataclass

from src.identity.models import DashboardRole, DataScope
from src.permissions.models import ToolOperation
from src.schemas.tasks import AgentName

# Exact Role x Agent access policy (fail-closed default deny)
ROLE_AGENT_SCOPE_MATRIX: dict[DashboardRole, dict[AgentName, DataScope]] = {
    DashboardRole.ADMIN: {
        AgentName.NEXUS: DataScope.ADMIN_SCOPE,
        AgentName.FINN: DataScope.ADMIN_SCOPE,
        AgentName.SHERLOCK: DataScope.ADMIN_SCOPE,
        AgentName.ATLAS: DataScope.ADMIN_SCOPE,
    },
    DashboardRole.RISK_ANALYST: {
        AgentName.NEXUS: DataScope.RISK_SCOPE,
        AgentName.FINN: DataScope.RISK_SCOPE,
        AgentName.SHERLOCK: DataScope.RISK_SCOPE,
        # ATLAS is denied by default for risk_analyst
    },
    DashboardRole.BUSINESS_ANALYST: {
        AgentName.NEXUS: DataScope.BUSINESS_SCOPE,
        AgentName.FINN: DataScope.BUSINESS_SCOPE,
        AgentName.ATLAS: DataScope.BUSINESS_SCOPE,
        # SHERLOCK is denied by default for business_analyst
    },
    DashboardRole.CUSTOMER: {},
    DashboardRole.UNASSIGNED: {},
}


@dataclass(frozen=True, slots=True)
class FieldPolicy:
    """Configurable per-scope field allowlist and masking rules."""

    allowed_fields: frozenset[str]
    masked_fields: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ToolPolicy:
    """Policy governing an approved backend data tool."""

    tool_name: str
    allowed_agents: frozenset[AgentName]
    allowed_operations: frozenset[ToolOperation]
    requires_customer_id: bool
    max_customer_ids: int
    field_policies: dict[DataScope, FieldPolicy]


DEFAULT_TOOL_POLICIES: dict[str, ToolPolicy] = {
    "get_customer_financial_profile": ToolPolicy(
        tool_name="get_customer_financial_profile",
        allowed_agents=frozenset({AgentName.FINN}),
        allowed_operations=frozenset({ToolOperation.READ, ToolOperation.ANALYZE}),
        requires_customer_id=True,
        max_customer_ids=10,
        field_policies={
            DataScope.ADMIN_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {"customer_id", "segment", "risk_tier", "account_status", "created_at"}
                ),
            ),
            DataScope.RISK_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {"customer_id", "risk_tier", "account_status", "created_at"}
                ),
            ),
            DataScope.BUSINESS_SCOPE: FieldPolicy(
                allowed_fields=frozenset({"customer_id", "segment", "created_at"}),
                masked_fields=frozenset({"customer_id"}),
            ),
        },
    ),
    "get_account_balances": ToolPolicy(
        tool_name="get_account_balances",
        allowed_agents=frozenset({AgentName.FINN, AgentName.SHERLOCK}),
        allowed_operations=frozenset(
            {ToolOperation.READ, ToolOperation.ANALYZE, ToolOperation.INVESTIGATE}
        ),
        requires_customer_id=True,
        max_customer_ids=10,
        field_policies={
            DataScope.ADMIN_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {"account_id", "customer_id", "account_type", "balance", "currency", "status"}
                ),
            ),
            DataScope.RISK_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {"account_id", "customer_id", "account_type", "balance", "currency", "status"}
                ),
            ),
            DataScope.BUSINESS_SCOPE: FieldPolicy(
                allowed_fields=frozenset({"account_type", "balance", "currency"}),
            ),
        },
    ),
    "get_transaction_history": ToolPolicy(
        tool_name="get_transaction_history",
        allowed_agents=frozenset({AgentName.FINN, AgentName.SHERLOCK}),
        allowed_operations=frozenset(
            {ToolOperation.READ, ToolOperation.ANALYZE, ToolOperation.INVESTIGATE}
        ),
        requires_customer_id=True,
        max_customer_ids=5,
        field_policies={
            DataScope.ADMIN_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {
                        "transaction_id",
                        "customer_id",
                        "merchant_id",
                        "amount",
                        "currency",
                        "category",
                        "timestamp",
                        "status",
                    }
                ),
            ),
            DataScope.RISK_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {
                        "transaction_id",
                        "customer_id",
                        "merchant_id",
                        "amount",
                        "currency",
                        "category",
                        "timestamp",
                        "status",
                    }
                ),
            ),
            DataScope.BUSINESS_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {"merchant_id", "amount", "currency", "category", "timestamp"}
                ),
            ),
        },
    ),
    "get_fraud_alerts": ToolPolicy(
        tool_name="get_fraud_alerts",
        allowed_agents=frozenset({AgentName.SHERLOCK}),
        allowed_operations=frozenset({ToolOperation.READ, ToolOperation.INVESTIGATE}),
        requires_customer_id=True,
        max_customer_ids=10,
        field_policies={
            DataScope.ADMIN_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {
                        "alert_id",
                        "customer_id",
                        "transaction_id",
                        "severity",
                        "indicator_type",
                        "status",
                        "created_at",
                    }
                ),
            ),
            DataScope.RISK_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {
                        "alert_id",
                        "customer_id",
                        "transaction_id",
                        "severity",
                        "indicator_type",
                        "status",
                        "created_at",
                    }
                ),
            ),
        },
    ),
    "get_merchant_analytics": ToolPolicy(
        tool_name="get_merchant_analytics",
        allowed_agents=frozenset({AgentName.ATLAS}),
        allowed_operations=frozenset({ToolOperation.AGGREGATE, ToolOperation.ANALYZE}),
        requires_customer_id=False,
        max_customer_ids=0,
        field_policies={
            DataScope.ADMIN_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {"merchant_id", "merchant_name", "category", "total_volume", "tx_count"}
                ),
            ),
            DataScope.BUSINESS_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {"merchant_id", "merchant_name", "category", "total_volume", "tx_count"}
                ),
            ),
        },
    ),
    "get_customer_segmentation": ToolPolicy(
        tool_name="get_customer_segmentation",
        allowed_agents=frozenset({AgentName.ATLAS}),
        allowed_operations=frozenset({ToolOperation.AGGREGATE, ToolOperation.ANALYZE}),
        requires_customer_id=False,
        max_customer_ids=25,
        field_policies={
            DataScope.ADMIN_SCOPE: FieldPolicy(
                allowed_fields=frozenset(
                    {"segment_name", "customer_count", "avg_spend", "customer_id"}
                ),
            ),
            DataScope.BUSINESS_SCOPE: FieldPolicy(
                allowed_fields=frozenset({"segment_name", "customer_count", "avg_spend"}),
            ),
        },
    ),
}
