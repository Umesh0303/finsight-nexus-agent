"""Phase 20 tests: OpenAPI alignment, role/customer ID compatibility, and Postgres repos."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.agents.atlas.schemas import AtlasDashboardContract
from src.config.settings import Settings
from src.data_access.phase19_postgres_repos import (
    PostgresDashboardRepository,
    PostgresFraudCaseRepository,
)
from src.fraud_cases.schemas import (
    CaseReviewDecision,
    CaseStatus,
    CustomerVerificationStatus,
    FraudCaseAuditEntry,
    FraudCaseReviewRecord,
    FraudInvestigationCase,
)
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import UserProfileRecord
from src.identity.resolver import IdentityService
from src.main import create_app

_SECRET = "test-phase20-deployment-alignment-secret-32-bytes"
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


def _setup_app(role_map: dict[UUID, str]) -> Any:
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
            return UserProfileRecord(user_id=user_id, role=role, account_status="active")

    app.state.identity_service = IdentityService(
        settings=settings,
        jwt_verifier=SupabaseJWTVerifier(settings),
        profile_store=_ProfileStore(),
        audit_service=app.state.audit_service,
    )
    return app


def test_local_openapi_exposes_all_phase19_endpoints() -> None:
    app = _setup_app({})
    spec = app.openapi()
    paths = set(spec["paths"].keys())
    expected = {
        "/api/v1/agent/dashboards/generate",
        "/api/v1/agent/dashboards/{dashboard_id}",
        "/api/v1/agent/fraud-cases",
        "/api/v1/agent/fraud-cases/{case_id}",
        "/api/v1/agent/fraud-cases/{case_id}/verification",
        "/api/v1/agent/fraud-cases/{case_id}/review",
        "/api/v1/agent/tasks",
        "/api/v1/agent/tasks/{task_id}/result",
    }
    assert expected <= paths


@pytest.mark.asyncio
async def test_risk_fraud_analyst_profile_alias_maps_to_risk_analyst() -> None:
    uid = uuid4()
    app = _setup_app({uid: "RISK_FRAUD_ANALYST"})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Allowed: SHERLOCK fraud case creation with canonical CUST00001234
        created = await client.post(
            "/api/v1/agent/fraud-cases",
            json={"customer_id": "CUST00001234", "risk_level": "HIGH"},
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert created.status_code == 201
        assert created.json()["customer_id"] == "CUST00001234"

        # Denied: ATLAS business dashboard generation
        denied_dash = await client.post(
            "/api/v1/agent/dashboards/generate",
            json={"query": "Generate dashboard"},
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert denied_dash.status_code == 403

        # Invalid customer_id filter rejected with 422
        bad_filter = await client.get(
            "/api/v1/agent/fraud-cases?customer_id=not-a-valid-id!",
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert bad_filter.status_code == 422


@pytest.mark.asyncio
async def test_postgres_dashboard_and_fraud_case_repos_roundtrip() -> None:
    now = datetime.now(UTC)
    uid = uuid4()

    class _FakeConn:
        def __init__(self) -> None:
            self.queries: list[tuple[Any, Any]] = []
            self._next_rows: list[dict[str, Any]] = []

        async def execute(self, query: Any, params: Any = None) -> _FakeConn:
            self.queries.append((query, params))
            return self

        async def fetchone(self) -> dict[str, Any] | None:
            return self._next_rows[0] if self._next_rows else None

        async def fetchall(self) -> list[dict[str, Any]]:
            return list(self._next_rows)

    class _FakeUoW:
        def __init__(self, conn: _FakeConn) -> None:
            self.conn = conn

    class _FakeDB:
        schema = "agent_system"

        def __init__(self) -> None:
            self.cursor = _FakeConn()

        @asynccontextmanager
        async def unit_of_work(
            self,
            *,
            actor_user_id: UUID | None = None,
            actor_role: str | None = None,
            actor_scope: str | None = None,
            actor_customer_id: str | None = None,
            is_worker: bool = False,
        ) -> Any:
            _ = (actor_user_id, actor_role, actor_scope, actor_customer_id, is_worker)
            yield _FakeUoW(self.cursor)

    db = _FakeDB()
    dash_repo = PostgresDashboardRepository(db)  # type: ignore[arg-type]
    dash = AtlasDashboardContract(
        dashboard_id="dash-test01",
        title="Test Dashboard",
        description="Test",
        generated_at=now,
        data_source="synthetic_fixture",
    )
    await dash_repo.save(dash, generated_by=uid, generated_by_role="business_analyst")
    assert len(db.cursor.queries) == 1
    db.cursor._next_rows = [{"dashboard_payload": dash.model_dump(mode="json")}]
    loaded_dash = await dash_repo.get("dash-test01")
    assert loaded_dash is not None
    assert loaded_dash.dashboard_id == "dash-test01"

    case_repo = PostgresFraudCaseRepository(db)  # type: ignore[arg-type]
    assert case_repo.next_case_id().startswith("CASE-")
    case = FraudInvestigationCase(
        case_id="CASE-TEST01",
        customer_id="CUST00001234",
        status=CaseStatus.CONFIRMED_FRAUD,
        risk_level="HIGH",
        risk_score="88.00",
        sherlock_summary="Test",
        evidence_references=["sherlock://synthetic_fixture/alerts/1"],
        customer_verification_status=CustomerVerificationStatus.CONFIRMED_UNAUTHORIZED,
        created_by=uid,
        created_at=now,
        updated_at=now,
        reviewed_at=now,
        reviews=[
            FraudCaseReviewRecord(
                review_id="rev-1",
                case_id="CASE-TEST01",
                reviewer_id=uid,
                reviewer_role="risk_analyst",
                decision=CaseReviewDecision.CONFIRM_FRAUD,
                decision_reason="Verified",
                evidence_references=["sherlock://synthetic_fixture/alerts/1"],
                idempotency_key="idem-1",
                reviewed_at=now,
            )
        ],
        audit_history=[
            FraudCaseAuditEntry(
                audit_id="aud-1",
                case_id="CASE-TEST01",
                actor_id=uid,
                actor_role="risk_analyst",
                action="review_confirm_fraud",
                previous_status=CaseStatus.PENDING_REVIEW,
                new_status=CaseStatus.CONFIRMED_FRAUD,
                reason="Verified",
                timestamp=now,
            )
        ],
    )
    db.cursor.queries.clear()
    await case_repo.save(case)
    # 1 case upsert + 1 evidence insert + 1 review insert
    assert len(db.cursor.queries) == 3


def test_migration_0007_and_rollback_security_invariants() -> None:
    sql_text = Path("migrations/0007_phase19_agent_cases_and_dashboards.sql").read_text(
        encoding="utf-8"
    )
    rollback_text = Path(
        "migrations/rollback_0007_phase19_agent_cases_and_dashboards.sql"
    ).read_text(encoding="utf-8")

    for table in (
        "agent_system.fraud_investigation_cases",
        "agent_system.fraud_case_evidence",
        "agent_system.customer_verification_records",
        "agent_system.fraud_case_reviews",
        "agent_system.agent_dashboard_results",
    ):
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql_text
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql_text
        assert f"REVOKE ALL ON TABLE {table} FROM PUBLIC" in sql_text
        assert f"REVOKE ALL ON TABLE {table} FROM anon" in sql_text
        assert f"REVOKE ALL ON TABLE {table} FROM authenticated" in sql_text
        assert f"DROP TABLE IF EXISTS {table}" in rollback_text
    assert "CREATE POLICY p_fraud_cases_all" in sql_text
    assert "CREATE POLICY p_agent_dashboards_all" in sql_text
    assert "idx_fraud_cases_customer_updated" in sql_text
    assert "nexus_api_role" in sql_text
    assert "nexus_worker_role" in sql_text

    sql_0008 = Path("migrations/0008_phase20_risk_analyst_agent_tasks_rls.sql").read_text(
        encoding="utf-8"
    )
    rb_0008 = Path("migrations/rollback_0008_phase20_risk_analyst_agent_tasks_rls.sql").read_text(
        encoding="utf-8"
    )
    assert "'risk_analyst'" in sql_0008
    assert "p_agent_tasks_select" in sql_0008
    assert "p_agent_tasks_insert" in sql_0008
    assert "p_agent_tasks_update" in sql_0008
    assert "'risk_analyst'" not in rb_0008
