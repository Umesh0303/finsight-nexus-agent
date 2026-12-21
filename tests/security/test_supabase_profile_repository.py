"""Offline tests for the existing public.profiles PostgREST contract."""

from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from src.config.settings import Settings
from src.data_access.supabase_repo import SupabasePostgRESTRepository, SupabaseProfileStore


@pytest.mark.asyncio
async def test_profile_store_reads_existing_schema_with_user_jwt_and_rls_headers() -> None:
    user_id = uuid4()
    full_profile_row = {
        "id": str(user_id),
        "display_name": "Synthetic Analyst",
        "full_name": "Synthetic Analyst",
        "avatar_url": None,
        "email": "analyst@example.invalid",
        "role": "risk_analyst",
        "account_status": "active",
        "status": "active",
        "auth_provider": "email",
        "customer_id": None,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
        "last_login_at": None,
    }
    observed: dict[str, str] = {}

    def handle_request(request: httpx.Request) -> httpx.Response:
        observed["resource"] = request.url.path
        observed["select"] = request.url.params["select"]
        observed["id_filter"] = request.url.params["id"]
        observed["limit"] = request.url.params["limit"]
        observed["apikey"] = request.headers["apikey"]
        observed["authorization"] = request.headers["authorization"]
        selected_fields = observed["select"].split(",")
        selected_row = {field: full_profile_row[field] for field in selected_fields}
        return httpx.Response(200, json=[selected_row])

    settings = Settings(
        _env_file=None,
        supabase_url="https://synthetic-project.supabase.co",
        supabase_anon_key=SecretStr("synthetic-anon-key"),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_request)) as client:
        repository = SupabasePostgRESTRepository(settings, http_client=client)
        store = SupabaseProfileStore(repository)
        profile = await store.get_user_profile(
            user_id=user_id,
            user_jwt="synthetic-user-jwt",
        )

    assert profile is not None
    assert profile.user_id == user_id
    assert profile.role == "risk_analyst"
    assert profile.account_status == "active"
    assert profile.customer_id is None
    assert observed == {
        "resource": "/rest/v1/profiles",
        "select": "id,role,account_status,customer_id",
        "id_filter": f"eq.{user_id}",
        "limit": "1",
        "apikey": "synthetic-anon-key",
        "authorization": "Bearer synthetic-user-jwt",
    }
