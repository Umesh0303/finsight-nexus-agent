"""Phase 18.1 automated tests: Gemini wiring, TASK_EXECUTION_MODE, and ATLAS contracts."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr, ValidationError
from src.agents.atlas.agent import AtlasAgent
from src.agents.atlas.contracts import (
    ATLAS_AGGREGATE_CONTRACT_METADATA,
    CustomerSegmentRow,
    CustomerSegmentsQuery,
    MerchantMetricRow,
    MerchantMetricsQuery,
)
from src.agents.atlas.schemas import BusinessIntent
from src.agents.finn.agent import FinnAgent
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.sherlock.agent import SherlockAgent
from src.agents.sherlock.schemas import FraudIntent
from src.api.dependencies import get_nexus_orchestrator
from src.api.exceptions import AppError
from src.audit.service import AuditService
from src.config.settings import Settings
from src.identity.jwt_verifier import SupabaseJWTVerifier
from src.identity.models import DashboardRole, DataScope, IdentityContext, UserProfileRecord
from src.identity.resolver import IdentityService
from src.integrations.gemini_client import GeminiLLMClient
from src.main import create_app
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName, TaskStatus

_SECRET = "phase18-1-synthetic-hs256-secret-32chars"
_ISSUER = "https://example.supabase.co/auth/v1"


def _mint(uid: UUID) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(uid),
            "iss": _ISSUER,
            "aud": "authenticated",
            "exp": int((now + timedelta(minutes=10)).timestamp()),
            "iat": int(now.timestamp()),
        },
        _SECRET,
        algorithm="HS256",
    )


def _admin_identity() -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        account_status="active",
        request_id="req-phase18-1",
        authorized_scope=DataScope.ADMIN_SCOPE,
    )


def test_nexus_orchestrator_wires_gemini_to_finn_sherlock_and_atlas() -> None:
    perm = PermissionEngine(audit_service=AuditService())
    settings_with_key = Settings(
        _env_file=None,
        gemini_api_key=SecretStr("synthetic-gemini-key-for-wiring-test"),
    )
    orch = NexusOrchestrator(permission_engine=perm, settings=settings_with_key)
    adapters = orch._execution_manager._adapters
    assert isinstance(adapters[AgentName.FINN], FinnAgent)
    assert isinstance(adapters[AgentName.SHERLOCK], SherlockAgent)
    assert isinstance(adapters[AgentName.ATLAS], AtlasAgent)
    assert isinstance(adapters[AgentName.FINN]._classifier._llm_client, GeminiLLMClient)
    assert isinstance(adapters[AgentName.SHERLOCK]._classifier._llm_client, GeminiLLMClient)
    assert isinstance(adapters[AgentName.ATLAS]._classifier._llm_client, GeminiLLMClient)

    settings_without_key = Settings(_env_file=None)
    orch_no_key = NexusOrchestrator(permission_engine=perm, settings=settings_without_key)
    no_key_adapters = orch_no_key._execution_manager._adapters
    assert no_key_adapters[AgentName.FINN]._classifier._llm_client is None
    assert no_key_adapters[AgentName.SHERLOCK]._classifier._llm_client is None
    assert no_key_adapters[AgentName.ATLAS]._classifier._llm_client is None


@pytest.mark.asyncio
async def test_sherlock_and_atlas_gemini_invocation_deterministic_bypass_and_fallback() -> None:
    class _SpyLLM:
        def __init__(self, *, response: Any = None, exc: Exception | None = None) -> None:
            self.calls = 0
            self._response = response
            self._exc = exc

        async def generate_structured(
            self, *, model: str, system_prompt: str, user_prompt: str, schema: type[Any]
        ) -> Any:
            _ = (model, system_prompt, user_prompt)
            self.calls += 1
            if self._exc is not None:
                raise self._exc
            return schema.model_validate(self._response)

    perm = PermissionEngine(audit_service=AuditService())
    ident = _admin_identity()

    # 1. Ambiguous query invokes LLM for SHERLOCK & ATLAS
    sherlock_llm = _SpyLLM(response={"intent": FraudIntent.VELOCITY_ANALYSIS.value})
    sherlock = SherlockAgent(permission_engine=perm, llm_client=sherlock_llm)
    s_ctx = await perm.authorize_agent(identity=ident, agent=AgentName.SHERLOCK)
    s_res = await sherlock.investigate(
        identity=ident,
        agent_ctx=s_ctx,
        query="Please review this customer behavior",
        customer_id=uuid4(),
    )
    assert sherlock_llm.calls == 1
    assert s_res.intent == FraudIntent.VELOCITY_ANALYSIS

    # Deterministic keyword query bypasses LLM
    await sherlock.investigate(
        identity=ident,
        agent_ctx=s_ctx,
        query="Check duplicate charges",
        customer_id=uuid4(),
    )
    assert sherlock_llm.calls == 1

    # Failure / timeout falls back safely without fabricating facts
    failing_sherlock = SherlockAgent(
        permission_engine=perm,
        llm_client=_SpyLLM(exc=AppError("Timeout", status_code=504, error_code="llm_timeout")),
    )
    s_fallback = await failing_sherlock.investigate(
        identity=ident,
        agent_ctx=s_ctx,
        query="Please review this customer behavior",
        customer_id=uuid4(),
    )
    assert s_fallback.intent == FraudIntent.COMPREHENSIVE_INVESTIGATION
    assert s_fallback.is_mock is True

    # 2. ATLAS ambiguous query invokes LLM + fallback on error
    atlas_llm = _SpyLLM(response={"intent": BusinessIntent.MERCHANT_PERFORMANCE.value})
    atlas = AtlasAgent(permission_engine=perm, llm_client=atlas_llm)
    a_ctx = await perm.authorize_agent(identity=ident, agent=AgentName.ATLAS)
    a_res = await atlas.analyze(
        identity=ident,
        agent_ctx=a_ctx,
        query="Give me an institutional overview",
    )
    assert atlas_llm.calls == 1
    assert a_res.intent == BusinessIntent.MERCHANT_PERFORMANCE

    await atlas.analyze(
        identity=ident,
        agent_ctx=a_ctx,
        query="Summarize customer segmentation",
    )
    assert atlas_llm.calls == 1

    failing_atlas = AtlasAgent(
        permission_engine=perm,
        llm_client=_SpyLLM(exc=RuntimeError("rate_limit_or_malformed")),
    )
    a_fallback = await failing_atlas.analyze(
        identity=ident,
        agent_ctx=a_ctx,
        query="Give me an institutional overview",
    )
    assert a_fallback.intent == BusinessIntent.GENERAL_BUSINESS_QUERY


@pytest.mark.asyncio
async def test_gemini_client_handles_rate_limit_retry_and_malformed_output() -> None:
    settings = Settings(_env_file=None, gemini_api_key=SecretStr("synthetic-key"))
    attempts = 0

    def _handler_malformed(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"error": "rate_limited"})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "{not-valid-json"}]}}]},
        )

    transport = httpx.MockTransport(_handler_malformed)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = GeminiLLMClient(settings, http_client=http_client, max_retries=1)
        from pydantic import BaseModel

        class _Out(BaseModel):
            intent: str

        with pytest.raises(AppError) as exc_info:
            await client.generate_structured(
                model="gemini-2.5-flash",
                system_prompt="Classify",
                user_prompt="Query",
                schema=_Out,
            )
        assert attempts == 2
        assert exc_info.value.error_code == "llm_invalid_output"


def test_settings_validates_task_execution_mode_and_persistence_backend() -> None:
    with pytest.raises(ValidationError, match="task_execution_mode='worker'"):
        Settings(
            _env_file=None,
            persistence_backend="memory",
            task_execution_mode="worker",
        )

    ok_settings = Settings(
        _env_file=None,
        persistence_backend="postgres",
        task_execution_mode="worker",
        database_url=SecretStr("postgresql://user:pass@localhost:5432/db"),
    )
    assert ok_settings.task_execution_mode == "worker"


@pytest.mark.asyncio
async def test_inline_and_worker_execution_modes_prevent_duplicate_execution() -> None:
    uid = uuid4()

    class _Store:
        async def get_user_profile(
            self, *, user_id: UUID, user_jwt: str
        ) -> UserProfileRecord | None:
            _ = user_jwt
            if user_id == uid:
                return UserProfileRecord(
                    user_id=uid, role="business_analyst", account_status="active"
                )
            return None

    # 1. Inline mode runs background task and completes
    inline_settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(_SECRET),
        supabase_jwt_issuer=_ISSUER,
        supabase_jwt_audience="authenticated",
        persistence_backend="memory",
        task_execution_mode="inline",
    )
    inline_app = create_app(settings=inline_settings)
    inline_app.state.identity_service = IdentityService(
        settings=inline_settings,
        jwt_verifier=SupabaseJWTVerifier(inline_settings),
        profile_store=_Store(),
        audit_service=inline_app.state.audit_service,
    )
    async with AsyncClient(transport=ASGITransport(app=inline_app), base_url="http://test") as c:
        r_in = await c.post(
            "/api/v1/agent/tasks",
            json={"query": "Analyze merchant performance"},
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert r_in.status_code == 202
        tid_in = r_in.json()["request_id"]
        await asyncio.sleep(0.15)
        st_in = await c.get(
            f"/api/v1/agent/tasks/{tid_in}",
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert st_in.status_code == 200
        assert st_in.json()["status"] == TaskStatus.COMPLETED.value

    # 2. Worker mode enqueues QUEUED task without launching inline executor
    worker_settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=SecretStr(_SECRET),
        supabase_jwt_issuer=_ISSUER,
        supabase_jwt_audience="authenticated",
        persistence_backend="postgres",
        task_execution_mode="worker",
        database_url=SecretStr("postgresql://user:pass@localhost:5432/db"),
    )
    worker_app = create_app(settings=worker_settings)
    # Use in-memory task/audit stores on app.state to test API enqueue behavior without live DB
    from src.memory.task_store import InMemoryTaskRepository

    mem_repo = InMemoryTaskRepository()
    in_mem_audit = AuditService()
    worker_app.state.task_repository = mem_repo
    worker_app.state.audit_service = in_mem_audit
    worker_app.state.identity_service = IdentityService(
        settings=worker_settings,
        jwt_verifier=SupabaseJWTVerifier(worker_settings),
        profile_store=_Store(),
        audit_service=in_mem_audit,
    )

    class _NoInlineOrchestrator:
        calls = 0

        async def run_task(self, **kwargs: object) -> object:
            _ = kwargs
            self.calls += 1
            raise AssertionError("Inline orchestrator must not run in worker mode.")

    spy_orch = _NoInlineOrchestrator()
    worker_app.dependency_overrides[get_nexus_orchestrator] = lambda: spy_orch

    async with AsyncClient(transport=ASGITransport(app=worker_app), base_url="http://test") as c:
        r_wk = await c.post(
            "/api/v1/agent/tasks",
            json={"query": "Analyze merchant performance"},
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert r_wk.status_code == 202
        tid_wk = r_wk.json()["request_id"]
        assert r_wk.json()["status"] == TaskStatus.QUEUED.value
        assert worker_app.state.background_tasks == set()
        assert worker_app.state.active_tasks == {}
        assert spy_orch.calls == 0

        st_wk = await c.get(
            f"/api/v1/agent/tasks/{tid_wk}",
            headers={"Authorization": f"Bearer {_mint(uid)}"},
        )
        assert st_wk.status_code == 200
        assert st_wk.json()["status"] == TaskStatus.QUEUED.value


def test_atlas_aggregate_contracts_validation_and_metadata() -> None:
    mq = MerchantMetricsQuery(
        category="groceries", start_date=date(2026, 1, 1), end_date=date(2026, 1, 31)
    )
    assert mq.limit == 50
    with pytest.raises(ValidationError):
        MerchantMetricsQuery(start_date=date(2026, 2, 1), end_date=date(2026, 1, 1))

    mrow = MerchantMetricRow(
        merchant_id="MRC001",
        merchant_name="Fresh Market Co",
        category="groceries",
        total_volume=Decimal("148500.00"),
        tx_count=1920,
    )
    assert mrow.tx_count == 1920

    cq = CustomerSegmentsQuery(segment_name="Affluent", min_cohort_size=10)
    assert cq.min_cohort_size == 10
    with pytest.raises(ValidationError):
        CustomerSegmentsQuery(min_cohort_size=2)
    with pytest.raises(ValidationError):
        CustomerSegmentRow(segment_name="Small", customer_count=4, avg_spend=Decimal("100.00"))

    assert ATLAS_AGGREGATE_CONTRACT_METADATA["merchant_metrics"]["transaction_mode"] == "READ ONLY"
    assert ATLAS_AGGREGATE_CONTRACT_METADATA["customer_segments"]["pii_allowed"] is False
