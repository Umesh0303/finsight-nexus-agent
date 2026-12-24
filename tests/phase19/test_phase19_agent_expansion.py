"""Phase 19 regression and capability tests for ATLAS, SHERLOCK, FINN, and NEXUS."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.agents.nexus.classifier import IntentClassifier
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import IntentCategory
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import (
    DashboardRole,
    DataScope,
    IdentityContext,
    UserProfileRecord,
)
from src.identity.resolver import IdentityService
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.permissions.models import CustomerDataRequest, ToolOperation
from src.schemas.tasks import AgentName, TaskStatus

_SECRET = "test-phase19-autonomous-agent-expansion-secret-32b"
_ISSUER = "https://example.supabase.co/auth/v1"


def _mint(sub: UUID) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(sub),
            "iss": _ISSUER,
            "aud": "authenticated",
            "exp": int((now + timedelta(minutes=15)).timestamp()),
            "iat": int(now.timestamp()),
        },
        _SECRET,
        algorithm="HS256",
    )


def _identity(
    role: DashboardRole,
    scope: DataScope,
    *,
    customer_id: str | None = None,
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        authorized_scope=scope,
        account_status="active",
        request_id="req-phase19",
        customer_id=customer_id,
    )


def _setup_app(role_map: dict[UUID, str], *, customer_map: dict[UUID, str] | None = None) -> Any:
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(_SECRET),
        supabase_jwt_issuer=_ISSUER,
        supabase_jwt_audience="authenticated",
    )
    app = create_app(settings=settings)

    class _ProfileStore:
        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            role = role_map.get(user_id)
            if role is None:
                return None
            return UserProfileRecord(
                user_id=user_id,
                role=role,
                account_status="active",
                customer_id=(customer_map or {}).get(user_id),
            )

    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_ProfileStore(),
        audit_service=app.state.audit_service,
    )
    return app


@pytest.mark.asyncio
async def test_atlas_interactive_dashboard_generation_filtering_and_rbac() -> None:
    biz_id = uuid4()
    risk_id = uuid4()
    cust_id = uuid4()
    app = _setup_app(
        {biz_id: "business_analyst", risk_id: "risk_analyst", cust_id: "customer"}
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        gen = await client.post(
            "/api/v1/agent/dashboards/generate",
            json={
                "query": "Generate an interactive business dashboard",
                "period_label": "last_30_days",
                "currency": "USD",
                "filters": {"category": "groceries"},
            },
            headers={"Authorization": f"Bearer {_mint(biz_id)}"},
        )
        assert gen.status_code == 200
        dash = gen.json()
        assert dash["dashboard_id"].startswith("dash-")
        assert dash["data_source"] == "synthetic_fixture"
        assert len(dash["kpis"]) >= 4
        chart_types = {c["chart_type"] for c in dash["charts"]}
        assert {"bar", "line", "donut", "pie"} <= chart_types
        # Filtered to groceries only (Fresh Market Co)
        bar_chart = next(c for c in dash["charts"] if c["chart_id"] == "merchant-volume-bar")
        assert len(bar_chart["data"]) == 1
        assert bar_chart["data"][0]["category"] == "groceries"
        assert len(dash["tables"]) >= 2

        fetched = await client.get(
            f"/api/v1/agent/dashboards/{dash['dashboard_id']}",
            headers={"Authorization": f"Bearer {_mint(biz_id)}"},
        )
        assert fetched.status_code == 200
        assert fetched.json()["dashboard_id"] == dash["dashboard_id"]

        for denied_uid in (risk_id, cust_id):
            denied = await client.post(
                "/api/v1/agent/dashboards/generate",
                json={"query": "Generate an interactive business dashboard"},
                headers={"Authorization": f"Bearer {_mint(denied_uid)}"},
            )
            assert denied.status_code == 403


@pytest.mark.asyncio
async def test_sherlock_fraud_case_lifecycle_hitl_and_idempotency() -> None:
    risk_id = uuid4()
    biz_id = uuid4()
    scoped_risk_id = uuid4()
    app = _setup_app(
        {risk_id: "risk_analyst", biz_id: "business_analyst", scoped_risk_id: "risk_analyst"},
        customer_map={scoped_risk_id: "CUST00018630"},
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Create case without evidence -> cannot CONFIRM_FRAUD
        created = await client.post(
            "/api/v1/agent/fraud-cases",
            json={
                "customer_id": "CUST00018630",
                "transaction_id": "TX-9001",
                "alert_id": "ALT-501",
                "risk_level": "HIGH",
                "risk_score": "78.00",
                "sherlock_summary": "High velocity debit pattern.",
                "evidence_references": [],
            },
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert created.status_code == 201
        case_id = created.json()["case_id"]
        assert created.json()["status"] == "INVESTIGATING"

        # 2. Confirm fraud without evidence fails (AI score alone cannot confirm fraud)
        no_ev = await client.post(
            f"/api/v1/agent/fraud-cases/{case_id}/review",
            json={
                "decision": "CONFIRM_FRAUD",
                "decision_reason": "Attempting confirm without evidence",
                "evidence_references": [],
                "idempotency_key": "rev-no-ev",
            },
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert no_ev.status_code == 422

        # 3. Record customer verification separately
        ver = await client.post(
            f"/api/v1/agent/fraud-cases/{case_id}/verification",
            json={
                "status": "CONFIRMED_UNAUTHORIZED",
                "outcome_notes": "Customer reported card was not in possession.",
            },
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert ver.status_code == 200
        assert ver.json()["customer_verification_status"] == "CONFIRMED_UNAUTHORIZED"
        assert len(ver.json()["verification_records"]) == 1
        assert ver.json()["status"] == "PENDING_REVIEW"

        # 4. Confirm fraud with evidence + idempotency
        confirm = await client.post(
            f"/api/v1/agent/fraud-cases/{case_id}/review",
            json={
                "decision": "CONFIRM_FRAUD",
                "decision_reason": (
                    "Verified unauthorized velocity burst with customer confirmation."
                ),
                "evidence_references": ["sherlock://synthetic_fixture/alerts/ALT-501"],
                "idempotency_key": "rev-confirm-1",
            },
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert confirm.status_code == 200
        assert confirm.json()["status"] == "CONFIRMED_FRAUD"
        assert len(confirm.json()["reviews"]) == 1
        assert len(confirm.json()["audit_history"]) == 3

        # 5. Idempotent replay returns 200 without duplicating review
        replay = await client.post(
            f"/api/v1/agent/fraud-cases/{case_id}/review",
            json={
                "decision": "CONFIRM_FRAUD",
                "decision_reason": (
                    "Verified unauthorized velocity burst with customer confirmation."
                ),
                "evidence_references": ["sherlock://synthetic_fixture/alerts/ALT-501"],
                "idempotency_key": "rev-confirm-1",
            },
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert replay.status_code == 200
        assert len(replay.json()["reviews"]) == 1

        # 6. Conflicting idempotency key returns 409
        conflict = await client.post(
            f"/api/v1/agent/fraud-cases/{case_id}/review",
            json={
                "decision": "MARK_NOT_FRAUD",
                "decision_reason": "Conflicting decision",
                "evidence_references": ["sherlock://synthetic_fixture/alerts/ALT-501"],
                "idempotency_key": "rev-confirm-1",
            },
            headers={"Authorization": f"Bearer {_mint(risk_id)}"},
        )
        assert conflict.status_code == 409

        # 7. Business analyst denied fraud case access
        denied_biz = await client.get(
            f"/api/v1/agent/fraud-cases/{case_id}",
            headers={"Authorization": f"Bearer {_mint(biz_id)}"},
        )
        assert denied_biz.status_code == 403

        # 8. Cross-customer access denied for scoped risk analyst
        denied_cross = await client.post(
            "/api/v1/agent/fraud-cases",
            json={"customer_id": "CUST99999999", "risk_level": "LOW"},
            headers={"Authorization": f"Bearer {_mint(scoped_risk_id)}"},
        )
        assert denied_cross.status_code == 403


@pytest.mark.asyncio
async def test_finn_structured_financial_intelligence_and_isolation() -> None:
    orch = NexusOrchestrator(permission_engine=PermissionEngine(audit_service=AuditService()))
    status, plan, result, error = await orch.run_task(
        task_id=uuid4(),
        identity=_identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE),
        query="Analyze my monthly spending and compare my income and expenses",
        customer_id="CUST00018630",
    )
    assert error is None
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert plan.selected_agents == [AgentName.FINN]
    assert result is not None
    finn_out = result.structured_outputs["finn"]
    assert finn_out["customer_id"] == "CUST00018630"
    assert "account_summary" in finn_out
    assert "income_summary" in finn_out
    assert "expense_summary" in finn_out
    assert "cash_flow" in finn_out
    assert isinstance(finn_out["spending_categories"], list)
    assert finn_out["data_source"] == "synthetic_fixture"

    # Cross-customer access denied at PermissionEngine
    perm = PermissionEngine(audit_service=AuditService())
    admin_ident = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    finn_ctx = await perm.authorize_agent(identity=admin_ident, agent=AgentName.FINN)
    with pytest.raises(AuthorizationError) as exc_info:
        await perm.authorize_data_request(
            identity=admin_ident,
            agent_ctx=finn_ctx,
            data_request=CustomerDataRequest(
                tool_name="get_transaction_history",
                operation=ToolOperation.READ,
                customer_ids=("CUST99999999",),
                requested_fields=("amount", "currency"),
                purpose="Cross-customer check",
                scoped_customer_ids=("CUST00018630",),
            ),
        )
    assert exc_info.value.error_code == "cross_customer_access_denied"


def test_nexus_phase19_intent_routing() -> None:
    classifier = IntentClassifier()
    assert classifier.classify("Generate an interactive business dashboard.") == (
        IntentCategory.BUSINESS_INTELLIGENCE,
        [AgentName.ATLAS],
    )
    assert classifier.classify("Show customers with unusual transaction activity.") == (
        IntentCategory.FRAUD_INVESTIGATION,
        [AgentName.SHERLOCK],
    )
    assert classifier.classify("Review fraud case CASE-001.") == (
        IntentCategory.FRAUD_INVESTIGATION,
        [AgentName.SHERLOCK],
    )
    assert classifier.classify("Compare my income and expenses.") == (
        IntentCategory.FINANCIAL_INTELLIGENCE,
        [AgentName.FINN],
    )


@pytest.mark.asyncio
async def test_nexus_multi_agent_structured_outputs_and_partial_results() -> None:
    admin_id = uuid4()
    app = _setup_app({admin_id: "admin"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        submit = await client.post(
            "/api/v1/agent/tasks",
            json={
                "query": "Analyze spending patterns, fraud alerts, and merchant dashboard",
                "customer_id": None,
            },
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        assert submit.status_code == 202
        task_id = submit.json()["request_id"]
        await asyncio.sleep(0.25)

        res = await client.get(
            f"/api/v1/agent/tasks/{task_id}/result",
            headers={"Authorization": f"Bearer {_mint(admin_id)}"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["partial_success"] is True
        assert "atlas" in body["structured_outputs"]
        assert body["structured_outputs"]["atlas"]["dashboard_id"].startswith("dash-")
