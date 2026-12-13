"""Phase 9 Step 2 (Section 2): Authorization, Role & Customer Data Isolation Tests."""

from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from src.api.dependencies import get_identity_context
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService, InMemoryAuditRepository
from src.config.settings import Settings
from src.identity.models import DashboardRole, DataScope
from src.main import create_app
from src.permissions.controller import PermissionEngine, project_and_mask_records
from src.permissions.models import CustomerDataRequest, ToolOperation
from src.schemas.tasks import AgentName
from src.tools.gateway import ApprovedToolGateway
from tests.phase9.security.conftest import make_identity


class TestRoleAndAgentIsolation:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("role", "scope", "agent"),
        [
            (DashboardRole.CUSTOMER, DataScope.NONE, AgentName.FINN),
            (DashboardRole.CUSTOMER, DataScope.NONE, AgentName.SHERLOCK),
            (DashboardRole.CUSTOMER, DataScope.NONE, AgentName.ATLAS),
            (DashboardRole.UNASSIGNED, DataScope.NONE, AgentName.FINN),
            (DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE, AgentName.SHERLOCK),
            (DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE, AgentName.ATLAS),
        ],
    )
    async def test_unauthorized_role_and_agent_combinations_denied(
        self,
        audit_service_pair: tuple[InMemoryAuditRepository, AuditService],
        role: DashboardRole,
        scope: DataScope,
        agent: AgentName,
    ) -> None:
        _, audit_svc = audit_service_pair
        perm = PermissionEngine(audit_service=audit_svc)
        identity = make_identity(role=role, scope=scope)
        with pytest.raises(AuthorizationError):
            await perm.authorize_agent(
                identity=identity, agent=agent, issued_by="nexus_orchestrator"
            )

    @pytest.mark.asyncio
    async def test_inactive_user_denied_at_permission_engine(
        self, audit_service_pair: tuple[InMemoryAuditRepository, AuditService]
    ) -> None:
        _, audit_svc = audit_service_pair
        perm = PermissionEngine(audit_service=audit_svc)
        inactive = make_identity(
            role=DashboardRole.RISK_ANALYST,
            scope=DataScope.RISK_SCOPE,
            account_status="suspended",
        )
        agent_ctx = await perm.authorize_agent(
            identity=inactive, agent=AgentName.SHERLOCK, issued_by="nexus_orchestrator"
        )
        req = CustomerDataRequest(
            tool_name="read_customer_transactions",
            operation=ToolOperation.READ,
            customer_ids=(uuid4(),),
            requested_fields=("transaction_id", "amount"),
            purpose="Investigate flagged transactions",
        )
        with pytest.raises(AuthorizationError):
            await perm.authorize_data_request(
                identity=inactive, agent_ctx=agent_ctx, data_request=req
            )


class TestCustomerIsolationAndToolGateway:
    @pytest.mark.asyncio
    async def test_cross_customer_and_unscoped_data_access_denied(
        self, audit_service_pair: tuple[InMemoryAuditRepository, AuditService]
    ) -> None:
        _, audit_svc = audit_service_pair
        perm = PermissionEngine(audit_service=audit_svc)
        cust_a = uuid4()
        cust_b = uuid4()
        risk_user = make_identity(role=DashboardRole.RISK_ANALYST, scope=DataScope.RISK_SCOPE)
        agent_ctx = await perm.authorize_agent(
            identity=risk_user, agent=AgentName.SHERLOCK, issued_by="nexus_orchestrator"
        )

        called = False

        async def _fetcher(
            customer_ids: tuple[UUID, ...], fields: tuple[str, ...]
        ) -> list[dict[str, Any]]:
            nonlocal called
            called = True
            return [{"customer_id": str(c)} for c in customer_ids]

        gateway = ApprovedToolGateway(
            permission_engine=perm,
            tool_registry={"read_customer_transactions": _fetcher},
        )
        req = CustomerDataRequest(
            tool_name="read_customer_transactions",
            operation=ToolOperation.READ,
            customer_ids=(cust_b,),
            scoped_customer_ids=(cust_a,),
            requested_fields=("transaction_id", "amount"),
            purpose="Cross-customer access test",
        )
        with pytest.raises(AuthorizationError):
            await gateway.invoke(identity=risk_user, agent_ctx=agent_ctx, data_request=req)
        assert called is False

    @pytest.mark.asyncio
    async def test_unallowlisted_tool_cannot_bypass_permission_engine(
        self, audit_service_pair: tuple[InMemoryAuditRepository, AuditService]
    ) -> None:
        _, audit_svc = audit_service_pair
        perm = PermissionEngine(audit_service=audit_svc)
        biz_user = make_identity(
            role=DashboardRole.BUSINESS_ANALYST, scope=DataScope.BUSINESS_SCOPE
        )
        agent_ctx = await perm.authorize_agent(
            identity=biz_user, agent=AgentName.ATLAS, issued_by="nexus_orchestrator"
        )
        gateway = ApprovedToolGateway(permission_engine=perm, tool_registry={})
        req = CustomerDataRequest(
            tool_name="drop_all_tables_sql",
            operation=ToolOperation.READ,
            customer_ids=(uuid4(),),
            requested_fields=("id",),
            purpose="Bypass attempt",
        )
        with pytest.raises(AuthorizationError):
            await gateway.invoke(identity=biz_user, agent_ctx=agent_ctx, data_request=req)

    def test_pii_projection_and_masking_strips_unpermitted_fields(self) -> None:
        records = [
            {
                "transaction_id": "txn-1",
                "amount": "120.50",
                "account_number": "123456789012",
                "ssn": "999-99-9999",
            }
        ]
        projected = project_and_mask_records(
            records,
            permitted_fields=("transaction_id", "amount", "account_number"),
            masked_fields=("account_number",),
        )
        assert len(projected) == 1
        assert "ssn" not in projected[0]
        assert projected[0]["account_number"] == "****9012"

    @pytest.mark.asyncio
    async def test_client_supplied_role_or_user_id_cannot_override_identity(
        self, sec_settings: Settings
    ) -> None:
        app = create_app(settings=sec_settings)
        customer = make_identity(role=DashboardRole.CUSTOMER, scope=DataScope.NONE)
        app.dependency_overrides[get_identity_context] = lambda: customer

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.post(
                "/api/v1/agent/tasks",
                json={
                    "query": "Analyze fraud risk",
                    "role": "admin",
                    "user_id": str(uuid4()),
                    "authorized_scope": "admin_scope",
                },
                headers={"X-User-Role": "admin", "X-Authorized-Scope": "admin_scope"},
            )
            # Customer is denied (403) or rejected by strict schema (422), never elevated
            assert resp.status_code in {403, 422}
