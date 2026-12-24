"""Typed identity, role, and trusted request context models."""

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator


class DashboardRole(StrEnum):
    """Canonical FinSight AI roles from public.profiles.role (app_user_role)."""

    ADMIN = "admin"
    BUSINESS_ANALYST = "business_analyst"
    RISK_ANALYST = "risk_analyst"
    CUSTOMER = "customer"
    UNASSIGNED = "unassigned"


class DataScope(StrEnum):
    """Authorized data scope derived from canonical dashboard role."""

    ADMIN_SCOPE = "admin_scope"
    RISK_SCOPE = "risk_scope"
    BUSINESS_SCOPE = "business_scope"
    NONE = "none"


ROLE_TO_SCOPE: dict[DashboardRole, DataScope] = {
    DashboardRole.ADMIN: DataScope.ADMIN_SCOPE,
    DashboardRole.RISK_ANALYST: DataScope.RISK_SCOPE,
    DashboardRole.BUSINESS_ANALYST: DataScope.BUSINESS_SCOPE,
    DashboardRole.CUSTOMER: DataScope.NONE,
    DashboardRole.UNASSIGNED: DataScope.NONE,
}

_PROFILE_ROLE_ALIASES: dict[str, DashboardRole] = {
    "risk_fraud_analyst": DashboardRole.RISK_ANALYST,
}


def normalize_profile_role(raw_role: str) -> DashboardRole:
    """Normalize a trusted server-side public.profiles.role value to DashboardRole."""
    cleaned = raw_role.strip().lower()
    return _PROFILE_ROLE_ALIASES.get(cleaned) or DashboardRole(cleaned)


class VerifiedTokenClaims(BaseModel):
    """Validated claims extracted from a cryptographically verified Supabase JWT."""

    model_config = ConfigDict(frozen=True)

    user_id: UUID
    issuer: str
    audience: str | list[str] | None = None
    expires_at: int
    not_before: int | None = None
    algorithm: str


class UserProfileRecord(BaseModel):
    """Trusted server-side profile record from public.profiles."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_id: UUID
    role: str
    account_status: str
    customer_id: str | None = None

    @field_validator("role", "account_status", mode="before")
    @classmethod
    def validate_non_blank_text(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Profile role and account_status must be non-empty strings.")
        return value.strip()

    @field_validator("customer_id", mode="before")
    @classmethod
    def validate_optional_customer_id(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Profile customer_id must be a non-empty TEXT string when set.")
        return value.strip()


class IdentityContext(BaseModel):
    """Immutable, server-resolved identity context for a single request.

    Clients and LLM outputs must never construct or mutate this model.
    """

    model_config = ConfigDict(frozen=True)

    user_id: UUID
    role: DashboardRole
    account_status: str
    auth_method: str = "supabase_jwt"
    request_id: str
    authorized_scope: DataScope
    customer_id: str | None = None
