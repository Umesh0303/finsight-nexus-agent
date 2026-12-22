"""Phase 9 Step 5: External Dependency Resilience & Lifecycle Recovery Tests."""

import asyncio
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from src.agents.atlas.agent import AtlasAgent
from src.agents.finn.agent import FinnAgent
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
from src.agents.sherlock.agent import SherlockAgent
from src.api.exceptions import AppError
from src.audit.service import AuditService, InMemoryAuditRepository
from src.config.settings import Settings
from src.data_access.supabase_repo import SupabasePostgRESTRepository, SupabaseProfileStore
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.main import create_app, lifespan
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName, TaskStatus


def _resilience_settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="development",
        debug=False,
        supabase_url="https://synthetic-resilience.supabase.co",
        supabase_anon_key=SecretStr("sb-anon-resilience-secret"),
        supabase_jwt_secret=SecretStr("resilience-jwt-secret-key-32bytes"),
        gemini_api_key=SecretStr("AIzaSyFakeResilienceKey"),
        finsight_rag_api_url="https://synthetic-rag.local",
        finsight_rag_api_key=SecretStr("rag-resilience-secret"),
    )


def _identity() -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        account_status="active",
        request_id="req-p9-resil-001",
        authorized_scope=DataScope.ADMIN_SCOPE,
    )


class TestSupabaseResilience:
    @pytest.mark.asyncio
    async def test_profile_store_validates_all_returned_profile_fields(self) -> None:
        user_id = uuid4()
        other_id = uuid4()
        invalid_rows = [
            ([{"id": str(user_id), "role": "risk_analyst"}], "invalid_profile_record"),
            (
                [
                    {
                        "id": str(other_id),
                        "role": "risk_analyst",
                        "account_status": "active",
                    }
                ],
                "profile_identity_mismatch",
            ),
            (
                [
                    {
                        "id": str(user_id),
                        "role": "superuser",
                        "account_status": "active",
                    }
                ],
                "invalid_profile_record",
            ),
            (
                [
                    {
                        "id": str(user_id),
                        "role": "risk_analyst",
                        "account_status": "active",
                        "email": "unexpected-field",
                    }
                ],
                "invalid_profile_record",
            ),
            (
                [
                    {
                        "id": str(user_id),
                        "role": "risk_analyst",
                        "account_status": "active",
                    },
                    {
                        "id": str(user_id),
                        "role": "risk_analyst",
                        "account_status": "active",
                    },
                ],
                "invalid_profile_record",
            ),
        ]

        for rows, expected_error in invalid_rows:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request, body=rows: httpx.Response(200, json=body)
                )
            ) as client:
                repository = SupabasePostgRESTRepository(
                    settings=_resilience_settings(),
                    http_client=client,
                )
                store = SupabaseProfileStore(repository=repository)
                with pytest.raises(AppError) as exc_info:
                    await store.get_user_profile(user_id=user_id, user_jwt="synthetic-jwt")
            assert exc_info.value.error_code == expected_error

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    json=[
                        {
                            "id": str(user_id),
                            "role": "RISK_ANALYST",
                            "account_status": "active",
                        }
                    ],
                )
            )
        ) as client:
            repository = SupabasePostgRESTRepository(
                settings=_resilience_settings(),
                http_client=client,
            )
            profile = await SupabaseProfileStore(repository=repository).get_user_profile(
                user_id=user_id,
                user_jwt="synthetic-jwt",
            )
        assert profile is not None
        assert profile.user_id == user_id
        assert profile.role == "risk_analyst"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status_code", [401, 403, 429, 500, 503])
    async def test_supabase_http_error_statuses_fail_closed_without_secret_leak(
        self, status_code: int
    ) -> None:
        settings = _resilience_settings()

        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code=status_code, json={"error": "upstream error"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            repo = SupabasePostgRESTRepository(settings=settings, http_client=client)
            store = SupabaseProfileStore(repository=repo)
            with pytest.raises(AppError) as exc_info:
                await store.get_user_profile(user_id=uuid4(), user_jwt="raw-jwt-should-not-leak")
            assert exc_info.value.status_code in {403, 502, 503}
            assert "raw-jwt-should-not-leak" not in str(exc_info.value)
            assert "sb-anon-resilience-secret" not in str(exc_info.value)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "exc_factory",
        [
            lambda req: httpx.ReadTimeout("supabase timeout", request=req),
            lambda req: httpx.ConnectError("supabase unreachable", request=req),
        ],
    )
    async def test_supabase_timeout_and_connect_error_fail_closed(
        self, exc_factory: Any
    ) -> None:
        settings = _resilience_settings()

        def _handler(request: httpx.Request) -> httpx.Response:
            raise exc_factory(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            repo = SupabasePostgRESTRepository(settings=settings, http_client=client)
            with pytest.raises((AppError, httpx.HTTPError)):
                await repo.fetch_scoped(
                    user_jwt="raw-jwt",
                    resource="transactions",
                    select_fields=("id", "amount"),
                    filters={"customer_id": "eq.cust-1"},
                )

    @pytest.mark.asyncio
    async def test_supabase_malformed_json_and_unexpected_schema_handled_safely(self) -> None:
        settings = _resilience_settings()

        def _bad_json(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code=200, content=b"{invalid json")

        async with httpx.AsyncClient(transport=httpx.MockTransport(_bad_json)) as client:
            repo = SupabasePostgRESTRepository(settings=settings, http_client=client)
            with pytest.raises(Exception) as exc_info:
                await repo.fetch_scoped(
                    user_jwt="raw-jwt",
                    resource="transactions",
                    select_fields=("id",),
                    filters={"customer_id": "eq.cust-1"},
                )
            assert isinstance(exc_info.value, AppError)
            assert exc_info.value.error_code == "invalid_data_response"
            assert "sb-anon-resilience-secret" not in str(exc_info.value)

        def _unexpected_schema(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code=200, json={"unexpected": "dict_instead_of_list"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(_unexpected_schema)) as client:
            repo = SupabasePostgRESTRepository(settings=settings, http_client=client)
            with pytest.raises(AppError) as exc_info:
                await repo.fetch_scoped(
                    user_jwt="raw-jwt",
                    resource="transactions",
                    select_fields=("id",),
                    filters={"customer_id": "eq.cust-1"},
                )
            assert exc_info.value.error_code == "invalid_data_response"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("reserved_filter", ["select", "limit"])
    async def test_supabase_rejects_reserved_filter_names(
        self, reserved_filter: str
    ) -> None:
        settings = _resilience_settings()

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=[{"id": "row"}])
            )
        ) as client:
            repo = SupabasePostgRESTRepository(settings=settings, http_client=client)
            with pytest.raises(AppError) as exc_info:
                await repo.fetch_scoped(
                    user_jwt="raw-jwt",
                    resource="transactions",
                    select_fields=("id",),
                    filters={reserved_filter: "unexpected"},
                )

        assert exc_info.value.error_code == "invalid_filter_name"


class TestGeminiAndRAGFaultInjection:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("status_code", [429, 500, 503])
    async def test_simulated_gemini_and_rag_failures_fail_safely_with_bounded_calls(
        self, status_code: int
    ) -> None:
        settings = _resilience_settings()
        calls = 0

        def _fault_handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(status_code=status_code, json={"error": "rate_or_server_err"})

        class _FaultyExternalAgent:
            def __init__(self, name: str, client: httpx.AsyncClient) -> None:
                self._name = name
                self._client = client

            @property
            def agent_name(self) -> str:
                return self._name

            async def execute(
                self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
            ) -> SubAgentResponse:
                _ = (task, agent_ctx)
                resp = await self._client.get(f"{settings.finsight_rag_api_url}/context")
                if resp.status_code >= 400:
                    raise RuntimeError(f"External dependency returned HTTP {resp.status_code}")
                return SubAgentResponse(
                    agent_name=AgentName(self._name),
                    execution_status="success",
                    is_mock=True,
                )

        audit_svc = AuditService(repository=InMemoryAuditRepository())
        perm = PermissionEngine(audit_service=audit_svc)
        async with httpx.AsyncClient(transport=httpx.MockTransport(_fault_handler)) as client:
            orch = NexusOrchestrator(
                permission_engine=perm,
                adapters={
                    AgentName.FINN: _FaultyExternalAgent("finn", client),
                    AgentName.SHERLOCK: SherlockAgent(permission_engine=perm),
                    AgentName.ATLAS: AtlasAgent(permission_engine=perm),
                },
                max_retries=1,
            )
            status, _, result, _ = await orch.run_task(
                task_id=uuid4(),
                identity=_identity(),
                query="Summarize spending and investigate fraud velocity",
                customer_id=uuid4(),
            )
        assert calls == 1
        assert result is not None
        assert AgentName.FINN in result.failed_agents
        assert AgentName.SHERLOCK in result.successful_agents
        assert status == TaskStatus.PARTIAL

    @pytest.mark.asyncio
    async def test_cancellation_during_external_call_and_lifespan_shutdown(self) -> None:
        started = asyncio.Event()
        completed_cleanly = False

        async def _background_job() -> None:
            nonlocal completed_cleanly
            started.set()
            await asyncio.sleep(0.05)
            completed_cleanly = True

        app = create_app(settings=_resilience_settings())
        async with lifespan(app):
            task = asyncio.create_task(_background_job())
            app.state.background_tasks.add(task)
            task.add_done_callback(app.state.background_tasks.discard)
            await asyncio.wait_for(started.wait(), timeout=1.0)
        # Lifespan exit awaits in-flight background_tasks cleanly
        assert completed_cleanly is True

        # Cancellation during simulated external HTTP call
        async def _slow_transport(request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(2.0)
            return httpx.Response(200, json=[])

        async with httpx.AsyncClient(transport=httpx.MockTransport(_slow_transport)) as client:
            repo = SupabasePostgRESTRepository(
                settings=_resilience_settings(), http_client=client
            )
            fetch_task = asyncio.create_task(
                repo.fetch_scoped(
                    user_jwt="raw-jwt",
                    resource="transactions",
                    select_fields=("id",),
                    filters={"customer_id": "eq.cust-1"},
                )
            )
            await asyncio.sleep(0.02)
            fetch_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await fetch_task
        # Suppress unused import warning if FinnAgent isn't needed directly
        assert FinnAgent.__name__ == "FinnAgent"
