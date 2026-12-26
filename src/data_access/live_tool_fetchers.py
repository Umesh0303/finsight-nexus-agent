"""Read-only PostgreSQL ToolFetcher implementations for FINN, SHERLOCK, and ATLAS."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from psycopg import sql

from src.api.exceptions import AppError
from src.data_access.db import PostgresDatabase
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope, IdentityContext
from src.tools.gateway import ToolFetcher, get_active_gateway_identity

_ALLOWED_COLUMNS: frozenset[str] = frozenset(
    {
        # Verified public.accounts columns (no `balance` column exists)
        "account_id",
        "customer_id",
        "account_type",
        "branch_city",
        "open_date",
        "currency",
        "status",
        # Verified public.transactions columns (+ gateway aliases `amount`, `timestamp`)
        "transaction_id",
        "merchant_id",
        "amount",
        "amount_inr",
        "txn_type",
        "category",
        "timestamp",
        "txn_datetime",
        "is_international",
        "is_flagged",
        # Verified public.fraud_alerts columns
        "alert_id",
        "fraud_type",
        "rule_triggered",
        "alert_status",
        "assigned_analyst_id",
        "resolved_date",
        "loss_amount_inr",
        "alert_date",
        # Verified Phase 29 ATLAS aggregate gateway columns
        "merchant_name",
        "total_volume",
        "tx_count",
        "segment_name",
        "customer_count",
        "avg_spend",
    }
)

_RAW_FINANCIAL_ALLOWED_ROLES: frozenset[DashboardRole] = frozenset({DashboardRole.ADMIN})
_ATLAS_GATEWAY_ALLOWED_ROLES: frozenset[DashboardRole] = frozenset(
    {DashboardRole.ADMIN, DashboardRole.BUSINESS_ANALYST}
)


class UnsupportedLiveAnalyticsError(AppError):
    """Raised fail-closed when live analytics requires nonexistent Supabase tables."""

    def __init__(self, table_name: str) -> None:
        super().__init__(
            f"Live analytics source 'public.{table_name}' does not exist in FinSight Supabase.",
            status_code=501,
            error_code="unsupported_live_analytics_table",
        )


def _select_columns(fields: tuple[str, ...]) -> sql.Composed:
    """Validate and quote projected columns against an explicit allowlist."""
    if not fields:
        raise ValueError("At least one field must be requested.")
    for field in fields:
        if field not in _ALLOWED_COLUMNS:
            raise ValueError(f"Disallowed column projection '{field}'.")
    return sql.SQL(", ").join(sql.Identifier(f) for f in fields)


def _validate_actor_identity(
    identity: IdentityContext | None,
    *,
    allowed_roles: frozenset[DashboardRole] = _RAW_FINANCIAL_ALLOWED_ROLES,
) -> IdentityContext:
    """Fail closed unless a trusted, active, authorized IdentityContext is bound."""
    if identity is None:
        raise PermissionError("Trusted actor IdentityContext is required for database access.")
    if identity.account_status.strip().lower() != "active":
        raise PermissionError("Actor account is not active.")
    if identity.role not in allowed_roles:
        raise PermissionError(f"Role '{identity.role.value}' is not permitted for database tools.")
    expected_scope = ROLE_TO_SCOPE.get(identity.role, DataScope.NONE)
    if (
        identity.authorized_scope == DataScope.NONE
        or identity.authorized_scope != expected_scope
    ):
        raise PermissionError("Actor authorized_scope does not match canonical role scope.")
    return identity


def _normalize_atlas_rows(
    *,
    rows: list[dict[str, Any]],
    fields: tuple[str, ...],
    numeric_fields: frozenset[str],
    int_fields: frozenset[str],
    min_int_values: dict[str, int],
) -> list[dict[str, Any]]:
    """Validate and normalize aggregate rows returned by ATLAS PostgreSQL gateway functions."""
    normalized: list[dict[str, Any]] = []
    for raw_row in rows:
        if not isinstance(raw_row, dict):
            raise ValueError("Malformed ATLAS gateway response row.")
        clean_row: dict[str, Any] = {}
        for field in fields:
            if field not in raw_row or raw_row[field] is None:
                raise ValueError(f"ATLAS gateway response missing required field '{field}'.")
            value = raw_row[field]
            if field in int_fields:
                if isinstance(value, bool):
                    raise ValueError(f"ATLAS gateway field '{field}' must be an integer.")
                try:
                    int_val = int(value)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"ATLAS gateway field '{field}' must be an integer."
                    ) from exc
                min_allowed = min_int_values.get(field, 0)
                if int_val < min_allowed:
                    raise ValueError(
                        f"ATLAS gateway field '{field}' violates minimum threshold ({min_allowed})."
                    )
                clean_row[field] = int_val
            elif field in numeric_fields:
                if isinstance(value, bool):
                    raise ValueError(f"ATLAS gateway field '{field}' must be numeric.")
                try:
                    dec_val = Decimal(str(value))
                except (InvalidOperation, TypeError, ValueError) as exc:
                    raise ValueError(
                        f"ATLAS gateway field '{field}' must be numeric."
                    ) from exc
                if not dec_val.is_finite() or dec_val < Decimal("0"):
                    raise ValueError(
                        f"ATLAS gateway field '{field}' must be a non-negative finite number."
                    )
                clean_row[field] = f"{dec_val:.2f}"
            else:
                text_val = str(value).strip()
                if not text_val:
                    raise ValueError(f"ATLAS gateway field '{field}' must not be blank.")
                clean_row[field] = text_val
        normalized.append(clean_row)
    return normalized


def _resolve_text_customer_ids(
    actor: IdentityContext, customer_ids: Sequence[str | UUID]
) -> tuple[str, ...]:
    """Preserve TEXT customer_ids without casting to UUID and enforce mapped customer scope."""
    resolved: list[str] = []
    for raw_cid in customer_ids:
        cid_text = str(raw_cid).strip()
        if not cid_text:
            raise ValueError("customer_id must not be blank.")
        if actor.customer_id is not None and cid_text != actor.customer_id:
            raise PermissionError(
                "Requested customer_id does not match authenticated profile customer_id."
            )
        resolved.append(cid_text)
    return tuple(resolved)


class PostgresReadOnlyToolSource:
    """Read-only PostgreSQL gateway source propagating actor context & SET TRANSACTION READ ONLY."""

    def __init__(
        self,
        db: PostgresDatabase,
        *,
        identity: IdentityContext | None = None,
    ) -> None:
        self._db = db
        self._bound_identity = identity

    def _resolve_actor(
        self,
        *,
        allowed_roles: frozenset[DashboardRole] = _RAW_FINANCIAL_ALLOWED_ROLES,
    ) -> IdentityContext:
        return _validate_actor_identity(
            self._bound_identity or get_active_gateway_identity(),
            allowed_roles=allowed_roles,
        )

    async def _query_gateway(
        self,
        *,
        function_name: str,
        fields: tuple[str, ...],
        params: tuple[Any, ...],
        allowed_roles: frozenset[DashboardRole] = _RAW_FINANCIAL_ALLOWED_ROLES,
        read_only: bool = True,
    ) -> list[dict[str, Any]]:
        actor = self._resolve_actor(allowed_roles=allowed_roles)
        cols = _select_columns(fields)
        placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in params)
        query = sql.SQL("SELECT {cols} FROM {schema}.{fn}({args})").format(
            cols=cols,
            schema=sql.Identifier(self._db.schema),
            fn=sql.Identifier(function_name),
            args=placeholders,
        )
        async with self._db.unit_of_work(
            actor_user_id=actor.user_id,
            actor_role=actor.role.value,
            actor_scope=actor.authorized_scope.value,
            actor_customer_id=actor.customer_id,
        ) as uow:
            if read_only:
                await uow.conn.execute("SET TRANSACTION READ ONLY")
            cur = await uow.conn.execute(query, params)
            rows = await cur.fetchall()
            return [dict(row) for row in rows]

    async def fetch_accounts(
        self, customer_ids: Sequence[str | UUID], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        actor = self._resolve_actor()
        resolved_ids = _resolve_text_customer_ids(actor, customer_ids)
        if not resolved_ids:
            return []
        results: list[dict[str, Any]] = []
        for cid_text in resolved_ids:
            results.extend(
                await self._query_gateway(
                    function_name="gw_get_account_balances",
                    fields=fields,
                    params=(cid_text,),
                )
            )
        return results

    async def fetch_transactions(
        self, customer_ids: Sequence[str | UUID], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        actor = self._resolve_actor()
        resolved_ids = _resolve_text_customer_ids(actor, customer_ids)
        if not resolved_ids:
            return []
        results: list[dict[str, Any]] = []
        for cid_text in resolved_ids:
            results.extend(
                await self._query_gateway(
                    function_name="gw_get_transaction_history",
                    fields=fields,
                    params=(cid_text,),
                )
            )
        return results

    async def fetch_fraud_alerts(
        self, customer_ids: Sequence[str | UUID], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        actor = self._resolve_actor()
        resolved_ids = _resolve_text_customer_ids(actor, customer_ids)
        if not resolved_ids:
            return []
        results: list[dict[str, Any]] = []
        for cid_text in resolved_ids:
            results.extend(
                await self._query_gateway(
                    function_name="gw_get_fraud_alerts",
                    fields=fields,
                    params=(cid_text,),
                )
            )
        return results

    async def fetch_merchant_analytics(
        self, customer_ids: Sequence[str | UUID], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        if customer_ids:
            raise ValueError("get_merchant_analytics does not accept customer_ids.")
        rows = await self._query_gateway(
            function_name="gw_get_merchant_analytics",
            fields=fields,
            params=(),
            allowed_roles=_ATLAS_GATEWAY_ALLOWED_ROLES,
            read_only=False,
        )
        return _normalize_atlas_rows(
            rows=rows,
            fields=fields,
            numeric_fields=frozenset({"total_volume"}),
            int_fields=frozenset({"tx_count"}),
            min_int_values={"tx_count": 0},
        )

    async def fetch_customer_segmentation(
        self, customer_ids: Sequence[str | UUID], fields: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        if customer_ids:
            raise ValueError("get_customer_segmentation does not accept customer_ids.")
        rows = await self._query_gateway(
            function_name="gw_get_customer_segments",
            fields=fields,
            params=(),
            allowed_roles=_ATLAS_GATEWAY_ALLOWED_ROLES,
            read_only=False,
        )
        return _normalize_atlas_rows(
            rows=rows,
            fields=fields,
            numeric_fields=frozenset({"avg_spend"}),
            int_fields=frozenset({"customer_count"}),
            min_int_values={"customer_count": 5},
        )

    def as_finn_registry(self) -> dict[str, ToolFetcher]:
        return {
            "get_account_balances": self.fetch_accounts,
            "get_transaction_history": self.fetch_transactions,
        }

    def as_sherlock_registry(self) -> dict[str, ToolFetcher]:
        return {
            "get_transaction_history": self.fetch_transactions,
            "get_fraud_alerts": self.fetch_fraud_alerts,
        }

    def as_atlas_registry(self) -> dict[str, ToolFetcher]:
        return {
            "get_merchant_analytics": self.fetch_merchant_analytics,
            "get_customer_segmentation": self.fetch_customer_segmentation,
        }
