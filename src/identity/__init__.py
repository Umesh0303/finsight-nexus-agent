"""Identity and authentication package."""

from src.identity.jwt_verifier import JWKProvider, SupabaseJWTVerifier
from src.identity.models import (
    ROLE_TO_SCOPE,
    DashboardRole,
    DataScope,
    IdentityContext,
    UserProfileRecord,
    VerifiedTokenClaims,
)
from src.identity.resolver import IdentityService, ProfileStore

__all__ = [
    "ROLE_TO_SCOPE",
    "DashboardRole",
    "DataScope",
    "IdentityContext",
    "IdentityService",
    "JWKProvider",
    "ProfileStore",
    "SupabaseJWTVerifier",
    "UserProfileRecord",
    "VerifiedTokenClaims",
]
