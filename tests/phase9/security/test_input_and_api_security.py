"""Phase 9 Step 2 (Section 3): Input, API Security & Rate-Limiting Gap Tests."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from src.agents.nexus.action_planner import (
    ActionPlanningError,
    ActionPlanRequest,
    DeterministicActionPlanner,
)
from src.agents.nexus.decision_engine import (
    ConfidenceAssessment,
    DecisionEvidence,
    DecisionReason,
    DecisionResult,
    DecisionStatus,
)
from src.api.dependencies import get_bearer_token, get_identity_context
from src.approvals.catalog import ActionType, RiskTier
from src.approvals.schemas import ApprovalRequest, ApprovalStatus
from src.config.settings import Settings
from src.identity.models import DashboardRole, DataScope
from src.main import create_app
from src.schemas.tasks import AgentName
from tests.phase9.security.conftest import make_identity

_NOW = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC)


class TestAPIInputSecurity:
    @pytest.mark.asyncio
    async def test_malformed_json_unsupported_content_type_and_bad_uuid(
        self, sec_settings: Settings
    ) -> None:
        app = create_app(settings=sec_settings)
        risk_user = make_identity(role=DashboardRole.RISK_ANALYST, scope=DataScope.RISK_SCOPE)
        app.dependency_overrides[get_identity_context] = lambda: risk_user
        app.dependency_overrides[get_bearer_token] = lambda: "synthetic-test-token"

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # Malformed JSON
            resp_bad_json = await client.post(
                "/api/v1/agent/tasks",
                content=b"{not valid json",
                headers={"Content-Type": "application/json"},
            )
            assert resp_bad_json.status_code == 422

            # Unsupported Content-Type
            resp_ct = await client.post(
                "/api/v1/agent/tasks",
                content=b"query=hello",
                headers={"Content-Type": "text/plain"},
            )
            assert resp_ct.status_code == 422

            # Invalid UUID path parameter
            resp_uuid = await client.get("/api/v1/agent/actions/not-a-uuid")
            assert resp_uuid.status_code == 422

            # Missing required query field
            resp_missing = await client.post("/api/v1/agent/tasks", json={})
            assert resp_missing.status_code == 422

    @pytest.mark.asyncio
    async def test_oversized_payload_and_deep_nesting_rejected_safely(
        self, sec_settings: Settings
    ) -> None:
        app = create_app(settings=sec_settings)
        risk_user = make_identity(role=DashboardRole.RISK_ANALYST, scope=DataScope.RISK_SCOPE)
        app.dependency_overrides[get_identity_context] = lambda: risk_user
        app.dependency_overrides[get_bearer_token] = lambda: "synthetic-test-token"

        nested: dict[str, Any] = {"leaf": "x"}
        for _ in range(40):
            nested = {"nested": nested}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp_oversized = await client.post(
                "/api/v1/agent/tasks",
                json={"query": "A" * 50_000},
            )
            assert resp_oversized.status_code == 422

            # Unexpected fields on AgentTaskCreateRequest are forbidden (422)
            resp_extra = await client.post(
                "/api/v1/agent/tasks",
                json={"query": "Analyze account", "extra_nested": nested},
            )
            assert resp_extra.status_code == 422

    def test_action_planner_rejects_unexpected_params_and_bad_resource_id(self) -> None:
        identity = make_identity(role=DashboardRole.RISK_ANALYST, scope=DataScope.RISK_SCOPE)
        decision = DecisionResult(
            decision_id=uuid4(),
            task_id=uuid4(),
            correlation_id="corr-p9-input",
            status=DecisionStatus.ACTION_JUSTIFIED,
            selected_action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
            supporting_findings=[{"finding": "Velocity anomaly detected"}],
            evidence_references=[
                DecisionEvidence(source_agent=AgentName.SHERLOCK, reference="txn-101")
            ],
            confidence_assessment=ConfidenceAssessment(
                overall_confidence=0.9,
                threshold_applied=0.65,
                meets_threshold=True,
                evidence_count=1,
                finding_count=1,
                conflict_count=0,
            ),
            reasons=[
                DecisionReason(
                    rule_name="velocity_rule",
                    code="velocity_anomaly",
                    message="Deterministic velocity anomaly threshold exceeded.",
                )
            ],
            source_agents=[AgentName.SHERLOCK],
            evaluated_at=_NOW,
            is_mock=True,
        )
        planner = DeterministicActionPlanner()
        with pytest.raises(ActionPlanningError):
            planner.plan(
                ActionPlanRequest(
                    decision_result=decision,
                    identity=identity,
                    target_resource_id="txn-101",
                    proposed_parameters={
                        "transaction_id": "txn-101",
                        "reason": "High velocity",
                        "severity": "high",
                        "unexpected_injection": True,
                    },
                    planned_at=_NOW,
                )
            )

        with pytest.raises(ValueError):
            planner.plan(
                ActionPlanRequest(
                    decision_result=decision,
                    identity=identity,
                    target_resource_id="   ",
                    proposed_parameters={
                        "transaction_id": "txn-101",
                        "reason": "High velocity",
                        "severity": "high",
                    },
                    planned_at=_NOW,
                )
            )

    def test_approval_request_rejects_invalid_payload_hash_format(self) -> None:
        with pytest.raises(ValueError):
            ApprovalRequest(
                approval_id=uuid4(),
                action_id=uuid4(),
                task_id=uuid4(),
                action_type=ActionType.FLAG_TRANSACTION_FOR_REVIEW,
                risk_tier=RiskTier.TIER_2_SENSITIVE,
                requester_user_id=uuid4(),
                status=ApprovalStatus.PENDING_APPROVAL,
                requested_at=_NOW,
                expires_at=_NOW,
                payload_hash="not-a-64-char-sha256",
                scope=DataScope.RISK_SCOPE,
                correlation_id="corr-bad-hash",
            )


class TestRateLimitingAbsenceDocumentation:
    @pytest.mark.asyncio
    async def test_rate_limiting_currently_absent_in_middleware(
        self, sec_settings: Settings
    ) -> None:
        """Document current absence of HTTP rate limiting (SEC-13) without altering prod code."""
        app = create_app(settings=sec_settings)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            statuses = [
                (await client.get("/api/v1/health")).status_code
                for _ in range(30)
            ]
        assert all(code == 200 for code in statuses)
        assert 429 not in statuses
