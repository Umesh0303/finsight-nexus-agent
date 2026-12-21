"""Tests for security audit logging and credential scrubbing."""

from uuid import uuid4

import pytest
from src.api.exceptions import AuthenticationError, AuthorizationError
from src.audit.models import AuditEventType
from src.audit.service import AuditService
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.identity.resolver import IdentityService
from src.permissions.controller import PermissionEngine
from src.permissions.models import CustomerDataRequest, ToolOperation
from src.schemas.tasks import AgentName


async def test_audit_records_approved_and_denied_data_access() -> None:
    audit = AuditService()
    engine = PermissionEngine(audit_service=audit)
    admin_identity = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        account_status="active",
        request_id="req-audit-1",
        authorized_scope=DataScope.ADMIN_SCOPE,
    )
    agent_ctx = await engine.authorize_agent(identity=admin_identity, agent=AgentName.SHERLOCK)
    customer_id = uuid4()

    await engine.authorize_data_request(
        identity=admin_identity,
        agent_ctx=agent_ctx,
        data_request=CustomerDataRequest(
            tool_name="get_fraud_alerts",
            operation=ToolOperation.INVESTIGATE,
            customer_ids=(customer_id,),
            requested_fields=("alert_id", "severity"),
            purpose="Audit allow test",
            scoped_customer_ids=(customer_id,),
        ),
    )

    risk_identity = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.RISK_ANALYST,
        account_status="active",
        request_id="req-audit-2",
        authorized_scope=DataScope.RISK_SCOPE,
    )
    with pytest.raises(AuthorizationError):
        await engine.authorize_agent(identity=risk_identity, agent=AgentName.ATLAS)

    events = await audit.list_events(limit=20)
    event_types = {e.event_type for e in events}
    assert AuditEventType.AGENT_INVOCATION_ALLOWED in event_types
    assert AuditEventType.DATA_ACCESS_APPROVED in event_types
    assert AuditEventType.AGENT_INVOCATION_DENIED in event_types


async def test_audit_records_invalid_authentication() -> None:
    audit = AuditService()
    settings = Settings(_env_file=None, supabase_url="https://example.supabase.co")

    class _EmptyStore:
        async def get_user_profile(self, *, user_id: object, user_jwt: str) -> None:
            _ = (user_id, user_jwt)
            return None

    identity_svc = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_EmptyStore(),
        audit_service=audit,
    )

    with pytest.raises(AuthenticationError):
        await identity_svc.resolve_identity(token="malformed.jwt.token", request_id="req-auth-fail")

    events = await audit.list_events(event_type=AuditEventType.AUTH_FAILURE)
    assert len(events) == 1
    assert events[0].access_decision == "DENY"


async def test_sensitive_credentials_never_appear_in_audit_output() -> None:
    audit = AuditService()
    event = await audit.record(
        request_id="req-scrub",
        event_type=AuditEventType.AUTH_FAILURE,
        access_decision="DENY",
        reason_code="test_scrub",
        metadata={
            "authorization": "Bearer secret-jwt-token",
            "password": "my-secret-password",
            "api_key": "gemini-key-123",
            "nested": {"jwt_token": "eyJhbGciOi..."},
            "safe_field": "ok",
        },
    )
    assert event.metadata["authorization"] == "[REDACTED]"
    assert event.metadata["password"] == "[REDACTED]"
    assert event.metadata["api_key"] == "[REDACTED]"
    assert event.metadata["nested"]["jwt_token"] == "[REDACTED]"
    assert event.metadata["safe_field"] == "ok"
