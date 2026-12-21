"""Phase 9 Step 2 Remediation: Authenticated HTTP Security & Log Redaction Tests."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.approvals.catalog import ActionType, ResourceType, RiskTier
from src.approvals.engine import HumanInTheLoopApprovalEngine
from src.approvals.repository import InMemoryApprovalRepository
from src.approvals.risk_policy_evaluator import DeterministicRiskPolicyEvaluator
from src.approvals.schemas import compute_canonical_payload_hash
from src.audit.service import AuditService
from src.config.settings import Settings
from src.execution.adapters import AllowlistedAdapterRegistry
from src.execution.engine import ControlledActionExecutionEngine
from src.execution.repository import InMemoryExecutionRepository
from src.execution.schemas import ActionProposal
from src.execution.verifier import (
    DeterministicVerificationEngine,
    InMemoryVerificationRepository,
)
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import DashboardRole, DataScope, IdentityContext, UserProfileRecord
from src.identity.resolver import IdentityService
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName
from tests.phase9.security.conftest import InMemoryProfileStore, make_hs256_jwt


def _setup_authenticated_app(
    sec_settings: Settings,
    profiles: dict[UUID, UserProfileRecord],
) -> Any:
    """Create FastAPI app wired with real JWT verification & InMemoryProfileStore."""
    app = create_app(settings=sec_settings)
    audit_svc: AuditService = app.state.audit_service
    perm_engine: PermissionEngine = app.state.permission_engine
    app.state.identity_service = IdentityService(
        settings=sec_settings,
        jwt_verifier=SupabaseJWTVerifier(sec_settings),
        profile_store=InMemoryProfileStore(profiles),
        audit_service=audit_svc,
    )
    approval_repo = InMemoryApprovalRepository()
    execution_repo = InMemoryExecutionRepository()
    verif_repo = InMemoryVerificationRepository()
    evaluator = DeterministicRiskPolicyEvaluator(permission_engine=perm_engine)
    app.state.approval_repository = approval_repo
    app.state.execution_repository = execution_repo
    app.state.verification_repository = verif_repo
    app.state.approval_engine = HumanInTheLoopApprovalEngine(
        repository=approval_repo, policy_evaluator=evaluator, audit_service=audit_svc
    )
    app.state.execution_engine = ControlledActionExecutionEngine(
        approval_repository=approval_repo,
        execution_repository=execution_repo,
        adapter_registry=AllowlistedAdapterRegistry(),
        policy_evaluator=evaluator,
        permission_engine=perm_engine,
        verifier=DeterministicVerificationEngine(
            repository=verif_repo, audit_service=audit_svc
        ),
        audit_service=audit_svc,
    )
    return app


def _proposal_for(
    user_id: UUID,
    role: DashboardRole,
    scope: DataScope,
    *,
    now: datetime | None = None,
) -> ActionProposal:
    created_at = now or datetime.now(UTC)
    params: dict[str, Any] = {
        "report_scope": "segment",
        "period_label": "2026-Q4",
        "include_sections": ["kpi_summary"],
    }
    p_hash = compute_canonical_payload_hash(
        action_type=ActionType.GENERATE_BUSINESS_REPORT,
        target_resource_type=ResourceType.BUSINESS_REPORT.value,
        target_resource_id="biz-rep-http-01",
        permitted_scope=scope,
        payload=params,
    )
    return ActionProposal(
        action_id=uuid4(),
        task_id=uuid4(),
        source_agent=AgentName.ATLAS,
        action_type=ActionType.GENERATE_BUSINESS_REPORT,
        risk_tier=RiskTier.TIER_1_LOW,
        target_resource_type=ResourceType.BUSINESS_REPORT,
        target_resource_id="biz-rep-http-01",
        proposed_parameters=params,
        description="Create synthetic business report.",
        expected_outcome="Business report queued in mock store.",
        potential_impact="Mock-only synthetic report.",
        business_justification="Quarterly segment KPI review.",
        supporting_evidence=["kpi-http-1"],
        verification_criteria=["mock_report_created"],
        confidence_score=0.92,
        requires_human_approval=True,
        permitted_scope=scope,
        requester_user_id=user_id,
        requester_role=role,
        idempotency_key=f"idem-http-{uuid4()}",
        payload_hash=p_hash,
        created_at=created_at,
        expires_at=created_at + timedelta(hours=12),
        correlation_id="corr-http-sec",
        is_mock=True,
    )


class TestAuthenticatedHTTPSecurity:
    @pytest.mark.asyncio
    async def test_cross_user_task_isolation_and_idempotency_conflict(
        self, sec_settings: Settings
    ) -> None:
        user_a = uuid4()
        user_b = uuid4()
        app = _setup_authenticated_app(
            sec_settings,
            {
                user_a: UserProfileRecord(
                    user_id=user_a, role="business_analyst", account_status="active"
                ),
                user_b: UserProfileRecord(
                    user_id=user_b, role="business_analyst", account_status="active"
                ),
            },
        )
        tok_a = make_hs256_jwt(sub=str(user_a))
        tok_b = make_hs256_jwt(sub=str(user_b))

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp_create = await client.post(
                "/api/v1/agent/tasks",
                json={
                    "query": "Analyze velocity anomaly for customer",
                    "idempotency_key": "idem-http-task-1",
                    "metadata": {"view": "risk_dashboard"},
                },
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            assert resp_create.status_code == 202
            task_id = resp_create.json()["request_id"]

            # Cross-user retrieval returns 404 (non-disclosing)
            resp_get_b = await client.get(
                f"/api/v1/agent/tasks/{task_id}",
                headers={"Authorization": f"Bearer {tok_b}"},
            )
            assert resp_get_b.status_code == 404

            # Cross-user cancellation returns 404 (non-disclosing)
            resp_cancel_b = await client.post(
                f"/api/v1/agent/tasks/{task_id}/cancel",
                headers={"Authorization": f"Bearer {tok_b}"},
            )
            assert resp_cancel_b.status_code == 404

            # Same user reusing idempotency_key with different query returns 409
            resp_conflict = await client.post(
                "/api/v1/agent/tasks",
                json={
                    "query": "Different query payload with same key",
                    "idempotency_key": "idem-http-task-1",
                },
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            assert resp_conflict.status_code == 409

            bg = getattr(app.state, "background_tasks", set())
            if bg:
                await asyncio.gather(*list(bg), return_exceptions=True)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_body",
        [
            {"query": "Valid query", "unexpected_field": "x"},
            {"query": "Valid query", "metadata": {"deep": {"l2": {"l3": {"l4": "x"}}}}},
            {"query": "Valid query", "metadata": {"big": "A" * 300}},
            {"query": "Valid query", "metadata": {f"k{i}": i for i in range(25)}},
            {"query": "Valid query", "metadata": {"blob": "B" * 250, "blob2": "C" * 250} | {
                f"s{i}": "X" * 250 for i in range(18)
            }},
        ],
    )
    async def test_strict_extra_forbid_and_metadata_bounds_return_422(
        self, sec_settings: Settings, bad_body: dict[str, Any]
    ) -> None:
        user_a = uuid4()
        app = _setup_authenticated_app(
            sec_settings,
            {
                user_a: UserProfileRecord(
                    user_id=user_a, role="business_analyst", account_status="active"
                )
            },
        )
        tok_a = make_hs256_jwt(sub=str(user_a))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.post(
                "/api/v1/agent/tasks",
                json=bad_body,
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_http_unauthorized_approval_rejection_and_execution_denied(
        self, sec_settings: Settings
    ) -> None:
        requester_id = uuid4()
        reviewer_id = uuid4()
        customer_id = uuid4()
        biz_id = uuid4()
        admin_id = uuid4()
        app = _setup_authenticated_app(
            sec_settings,
            {
                requester_id: UserProfileRecord(
                    user_id=requester_id, role="business_analyst", account_status="active"
                ),
                reviewer_id: UserProfileRecord(
                    user_id=reviewer_id, role="business_analyst", account_status="active"
                ),
                customer_id: UserProfileRecord(
                    user_id=customer_id, role="customer", account_status="active"
                ),
                biz_id: UserProfileRecord(
                    user_id=biz_id, role="risk_analyst", account_status="active"
                ),
                admin_id: UserProfileRecord(
                    user_id=admin_id, role="admin", account_status="active"
                ),
            },
        )
        req_ctx = IdentityContext(
            user_id=requester_id,
            role=DashboardRole.BUSINESS_ANALYST,
            account_status="active",
            request_id="req-seed",
            authorized_scope=DataScope.BUSINESS_SCOPE,
        )
        evaluation_time = datetime.now(UTC)
        prop = _proposal_for(
            requester_id,
            DashboardRole.BUSINESS_ANALYST,
            DataScope.BUSINESS_SCOPE,
            now=evaluation_time,
        )
        await app.state.approval_engine.create_approval_request(
            proposal=prop, identity=req_ctx, now=evaluation_time
        )

        tok_req = make_hs256_jwt(sub=str(requester_id))
        tok_reviewer = make_hs256_jwt(sub=str(reviewer_id))
        tok_cust = make_hs256_jwt(sub=str(customer_id))
        tok_biz = make_hs256_jwt(sub=str(biz_id))
        tok_admin = make_hs256_jwt(sub=str(admin_id))

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # Requester and catalog-authorized same-scope reviewer can inspect pending requests.
            resp_req_get = await client.get(
                f"/api/v1/agent/actions/{prop.action_id}",
                headers={"Authorization": f"Bearer {tok_req}"},
            )
            resp_reviewer_get = await client.get(
                f"/api/v1/agent/actions/{prop.action_id}",
                headers={"Authorization": f"Bearer {tok_reviewer}"},
            )
            assert resp_req_get.status_code == 200
            assert resp_reviewer_get.status_code == 200

            # Same-scope visibility alone is not sufficient; this action excludes business roles.
            resp_biz_get = await client.get(
                f"/api/v1/agent/actions/{prop.action_id}",
                headers={"Authorization": f"Bearer {tok_biz}"},
            )
            assert resp_biz_get.status_code == 403

            # Unexpected field on ActionApprovalActionBody -> 422
            resp_extra = await client.post(
                f"/api/v1/agent/actions/{prop.action_id}/approve",
                json={
                    "expected_payload_hash": prop.payload_hash,
                    "approver_role": "admin",
                },
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert resp_extra.status_code == 422

            # Self-approval -> 403
            resp_self_app = await client.post(
                f"/api/v1/agent/actions/{prop.action_id}/approve",
                json={"expected_payload_hash": prop.payload_hash},
                headers={"Authorization": f"Bearer {tok_req}"},
            )
            assert resp_self_app.status_code == 403

            # Customer / cross-scope approval & rejection -> 403
            for tok in (tok_cust, tok_biz):
                r_app = await client.post(
                    f"/api/v1/agent/actions/{prop.action_id}/approve",
                    json={"expected_payload_hash": prop.payload_hash},
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert r_app.status_code == 403
                r_rej = await client.post(
                    f"/api/v1/agent/actions/{prop.action_id}/reject",
                    json={
                        "expected_payload_hash": prop.payload_hash,
                        "rejection_reason": "Unauthorized reject attempt.",
                    },
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert r_rej.status_code == 403

            # Self-rejection -> 403
            resp_self_rej = await client.post(
                f"/api/v1/agent/actions/{prop.action_id}/reject",
                json={
                    "expected_payload_hash": prop.payload_hash,
                    "rejection_reason": "Self reject attempt.",
                },
                headers={"Authorization": f"Bearer {tok_req}"},
            )
            assert resp_self_rej.status_code == 403

            # Admin approves
            resp_ok = await client.post(
                f"/api/v1/agent/actions/{prop.action_id}/approve",
                json={"expected_payload_hash": prop.payload_hash},
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert resp_ok.status_code == 200

            # After the decision, only requester, recorded approver, and admin retain read access.
            peer_after_decision = await client.get(
                f"/api/v1/agent/actions/{prop.action_id}",
                headers={"Authorization": f"Bearer {tok_reviewer}"},
            )
            owner_after_decision = await client.get(
                f"/api/v1/agent/actions/{prop.action_id}",
                headers={"Authorization": f"Bearer {tok_req}"},
            )
            admin_after_decision = await client.get(
                f"/api/v1/agent/actions/{prop.action_id}",
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert peer_after_decision.status_code == 403
            assert owner_after_decision.status_code == 200
            assert admin_after_decision.status_code == 200

            # Customer, cross-scope biz, and distinct admin cannot execute via HTTP -> 403
            for tok in (tok_cust, tok_biz, tok_admin):
                r_exec = await client.post(
                    f"/api/v1/agent/actions/{prop.action_id}/execute",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert r_exec.status_code == 403


class TestStructuredLogSecretProtection:
    @pytest.mark.asyncio
    async def test_caplog_never_exposes_jwts_secrets_or_passwords(
        self,
        sec_settings: Settings,
        caplog: pytest.LogCaptureFixture,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        secret_settings = sec_settings.model_copy(
            update={
                "supabase_anon_key": SecretStr("sb-secret-anon-9999"),
                "gemini_api_key": SecretStr("AIzaSyFakeSecretKey9999"),
            }
        )
        uid = uuid4()
        app = _setup_authenticated_app(
            secret_settings,
            {
                uid: UserProfileRecord(
                    user_id=uid, role="business_analyst", account_status="active"
                )
            },
        )
        bearer_jwt = make_hs256_jwt(sub=str(uid))
        bad_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJmYWtlIn0.badsig12345"

        with caplog.at_level(logging.INFO):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                await client.post(
                    "/api/v1/agent/tasks",
                    json={"query": "Analyze fraud risk"},
                    headers={"Authorization": f"Bearer {bad_jwt}"},
                )
                await client.post(
                    "/api/v1/agent/tasks",
                    json={"query": "Analyze fraud risk", "password": "MyRawPassword!123"},
                    headers={"Authorization": f"Bearer {bearer_jwt}"},
                )

        captured = capsys.readouterr()
        combined_logs = f"{caplog.text}\n{captured.out}\n{captured.err}"
        for sensitive in (
            bearer_jwt,
            bad_jwt,
            "sb-secret-anon-9999",
            "AIzaSyFakeSecretKey9999",
            "MyRawPassword!123",
            "phase9-synthetic-hs256-test-secret-key-32bytes",
        ):
            assert sensitive not in combined_logs
