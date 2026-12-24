"""Trusted server-side identity and role resolution service."""

from typing import Protocol
from uuid import UUID

from src.api.exceptions import AppError, AuthenticationError, AuthorizationError
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import (
    ROLE_TO_SCOPE,
    DashboardRole,
    DataScope,
    IdentityContext,
    UserProfileRecord,
    normalize_profile_role,
)


class ProfileStore(Protocol):
    """Server-side profile lookup contract (preserves RLS via user_jwt)."""

    async def get_user_profile(
        self, *, user_id: UUID, user_jwt: str
    ) -> UserProfileRecord | None: ...


class IdentityService:
    """Authenticates bearer tokens and resolves canonical server-side roles."""

    def __init__(
        self,
        *,
        settings: Settings,
        jwt_verifier: SupabaseJWTVerifier,
        profile_store: ProfileStore,
        audit_service: AuditService,
    ) -> None:
        self._settings = settings
        self._jwt_verifier = jwt_verifier
        self._profile_store = profile_store
        self._audit = audit_service

    async def resolve_identity(self, *, token: str, request_id: str) -> IdentityContext:
        """Verify JWT, resolve public.profiles role & status, and emit audit events."""
        try:
            claims = self._jwt_verifier.verify(token)
        except AuthenticationError as exc:
            await self._audit.record(
                request_id=request_id,
                event_type=AuditEventType.AUTH_FAILURE,
                access_decision="DENY",
                reason_code=exc.error_code,
            )
            raise

        await self._audit.record(
            request_id=request_id,
            event_type=AuditEventType.AUTH_SUCCESS,
            access_decision="ALLOW",
            reason_code="jwt_verified",
            user_id=claims.user_id,
            metadata={"algorithm": claims.algorithm},
        )

        try:
            profile = await self._profile_store.get_user_profile(
                user_id=claims.user_id,
                user_jwt=token,
            )
        except AppError as exc:
            await self._audit.record(
                request_id=request_id,
                event_type=AuditEventType.IDENTITY_DENIED,
                access_decision="DENY",
                reason_code="profile_lookup_failed",
                user_id=claims.user_id,
                metadata={"error_code": exc.error_code},
            )
            raise

        if profile is None:
            await self._audit.record(
                request_id=request_id,
                event_type=AuditEventType.IDENTITY_DENIED,
                access_decision="DENY",
                reason_code="profile_not_found",
                user_id=claims.user_id,
            )
            raise AuthorizationError(
                "User profile was not found or is not accessible.",
                error_code="profile_not_found",
            )

        if not isinstance(profile, UserProfileRecord):
            await self._audit.record(
                request_id=request_id,
                event_type=AuditEventType.IDENTITY_DENIED,
                access_decision="DENY",
                reason_code="invalid_profile_record",
                user_id=claims.user_id,
            )
            raise AuthorizationError(
                "User profile record is invalid.",
                error_code="invalid_profile_record",
            )
        if profile.user_id != claims.user_id:
            await self._audit.record(
                request_id=request_id,
                event_type=AuditEventType.IDENTITY_DENIED,
                access_decision="DENY",
                reason_code="profile_identity_mismatch",
                user_id=claims.user_id,
            )
            raise AuthorizationError(
                "User profile does not match the authenticated identity.",
                error_code="profile_identity_mismatch",
            )

        normalized_status = profile.account_status.strip().lower()
        allowed_statuses = {
            s.strip().lower() for s in self._settings.supabase_active_account_statuses
        }
        if normalized_status not in allowed_statuses:
            await self._audit.record(
                request_id=request_id,
                event_type=AuditEventType.IDENTITY_DENIED,
                access_decision="DENY",
                reason_code="account_inactive",
                user_id=claims.user_id,
                canonical_role=profile.role,
                metadata={"account_status": profile.account_status},
            )
            raise AuthorizationError(
                "Account is not active.",
                error_code="account_inactive",
            )

        try:
            role = normalize_profile_role(profile.role)
        except ValueError as exc:
            await self._audit.record(
                request_id=request_id,
                event_type=AuditEventType.IDENTITY_DENIED,
                access_decision="DENY",
                reason_code="unknown_role",
                user_id=claims.user_id,
                canonical_role=profile.role,
            )
            raise AuthorizationError(
                "User role is not recognized.",
                error_code="unknown_role",
            ) from exc

        if role in {DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED}:
            await self._audit.record(
                request_id=request_id,
                event_type=AuditEventType.IDENTITY_DENIED,
                access_decision="DENY",
                reason_code=f"role_{role.value}_denied",
                user_id=claims.user_id,
                canonical_role=role.value,
            )
            raise AuthorizationError(
                "Your role is not authorized to access the multi-agent system.",
                error_code=f"role_{role.value}_denied",
            )

        scope = ROLE_TO_SCOPE.get(role, DataScope.NONE)
        if scope == DataScope.NONE:
            await self._audit.record(
                request_id=request_id,
                event_type=AuditEventType.IDENTITY_DENIED,
                access_decision="DENY",
                reason_code="no_authorized_scope",
                user_id=claims.user_id,
                canonical_role=role.value,
            )
            raise AuthorizationError(
                "No authorized data scope for role.",
                error_code="no_authorized_scope",
            )

        identity = IdentityContext(
            user_id=claims.user_id,
            role=role,
            account_status=normalized_status,
            auth_method="supabase_jwt",
            request_id=request_id,
            authorized_scope=scope,
            customer_id=profile.customer_id,
        )
        await self._audit.record(
            request_id=request_id,
            event_type=AuditEventType.IDENTITY_RESOLVED,
            access_decision="ALLOW",
            reason_code="identity_authorized",
            user_id=identity.user_id,
            canonical_role=identity.role.value,
            metadata={"authorized_scope": identity.authorized_scope.value},
        )
        return identity
