"""RLS-preserving, parameterized Supabase PostgREST repository (no raw SQL)."""

import re
from typing import Any
from uuid import UUID

import httpx
from pydantic import ValidationError

from src.api.exceptions import AppError
from src.config.settings import Settings
from src.identity.models import UserProfileRecord, normalize_profile_role

_SAFE_COLUMN_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_RESERVED_FILTER_NAMES = frozenset({"select", "limit"})

ALLOWED_RESOURCES: frozenset[str] = frozenset(
    {
        "profiles",
        "customers",
        "accounts",
        "transactions",
        "fraud_alerts",
        "merchants",
    }
)


class SupabasePostgRESTRepository:
    """User-JWT-scoped PostgREST client preserving Supabase Row Level Security."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client

    def _base_headers(self, user_jwt: str) -> dict[str, str]:
        anon_key = self._settings.supabase_anon_key.get_secret_value()
        if not self._settings.supabase_url or not anon_key:
            raise AppError(
                "Supabase data access is not configured.",
                status_code=503,
                error_code="data_access_not_configured",
            )
        return {
            "apikey": anon_key,
            "Authorization": f"Bearer {user_jwt}",
            "Accept": "application/json",
        }

    async def health_ping(self) -> bool:
        """Check Supabase URL configuration without performing network I/O."""
        return bool(self._settings.supabase_url)

    async def fetch_scoped(
        self,
        *,
        user_jwt: str,
        resource: str,
        select_fields: tuple[str, ...],
        filters: dict[str, str],
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Execute a parameterized, RLS-preserving SELECT against an allowlisted resource."""
        if resource not in ALLOWED_RESOURCES:
            raise AppError(
                "Requested data resource is not permitted.",
                status_code=403,
                error_code="resource_not_permitted",
            )

        for field in select_fields:
            if not _SAFE_COLUMN_RE.fullmatch(field):
                raise AppError(
                    "Invalid field name in data request.",
                    status_code=422,
                    error_code="invalid_field_name",
                )

        if not select_fields:
            raise AppError(
                "At least one field must be selected.",
                status_code=422,
                error_code="empty_field_selection",
            )

        for filter_name in filters:
            if (
                not _SAFE_COLUMN_RE.fullmatch(filter_name)
                or filter_name in _RESERVED_FILTER_NAMES
            ):
                raise AppError(
                    "Invalid filter name in data request.",
                    status_code=422,
                    error_code="invalid_filter_name",
                )

        params: dict[str, str] = {
            **filters,
            "select": ",".join(select_fields),
            "limit": str(min(max(limit, 1), 100)),
        }
        url = f"{self._settings.supabase_url.rstrip('/')}/rest/v1/{resource}"
        headers = self._base_headers(user_jwt)

        try:
            if self._http_client is not None:
                resp = await self._http_client.get(url, headers=headers, params=params)
            else:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(url, headers=headers, params=params)
        except httpx.HTTPError as exc:
            raise AppError(
                "Unable to retrieve authorized records.",
                status_code=503,
                error_code="data_access_unavailable",
            ) from exc

        if resp.status_code >= 400:
            raise AppError(
                "Data retrieval was rejected by database policy.",
                status_code=403 if resp.status_code in {401, 403} else 502,
                error_code="data_access_rejected",
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise AppError(
                "Database returned an invalid data response.",
                status_code=502,
                error_code="invalid_data_response",
            ) from exc

        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise AppError(
                "Database returned an unexpected data response shape.",
                status_code=502,
                error_code="invalid_data_response",
            )
        return data


class SupabaseProfileStore:
    """Fetches canonical role & account_status from public.profiles using user JWT."""

    def __init__(self, repository: SupabasePostgRESTRepository) -> None:
        self._repo = repository

    async def get_user_profile(self, *, user_id: UUID, user_jwt: str) -> UserProfileRecord | None:
        rows = await self._repo.fetch_scoped(
            user_jwt=user_jwt,
            resource="profiles",
            select_fields=("id", "role", "account_status", "customer_id"),
            filters={"id": f"eq.{user_id}"},
            limit=1,
        )
        if not rows:
            return None
        if len(rows) != 1:
            raise AppError(
                "Database returned an unexpected number of profile records.",
                status_code=502,
                error_code="invalid_profile_record",
            )

        row = rows[0]
        allowed_keys = {"id", "role", "account_status", "customer_id"}
        required_keys = {"id", "role", "account_status"}
        if not required_keys.issubset(row) or not set(row).issubset(allowed_keys):
            raise AppError(
                "Database returned an invalid profile record.",
                status_code=502,
                error_code="invalid_profile_record",
            )
        try:
            raw_customer_id = row.get("customer_id")
            profile = UserProfileRecord(
                user_id=UUID(str(row["id"])),
                role=row["role"],
                account_status=row["account_status"],
                customer_id=str(raw_customer_id) if raw_customer_id is not None else None,
            )
            normalized_role = normalize_profile_role(profile.role).value
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise AppError(
                "Database returned an invalid profile record.",
                status_code=502,
                error_code="invalid_profile_record",
            ) from exc

        if profile.user_id != user_id:
            raise AppError(
                "Database returned a profile for an unexpected identity.",
                status_code=502,
                error_code="profile_identity_mismatch",
            )
        return profile.model_copy(update={"role": normalized_role})
