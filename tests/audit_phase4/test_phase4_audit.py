"""Targeted Phase 4 FINN security, date-boundary, and Decimal accuracy audit tests."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from src.agents.finn.agent import FinnAgent
from src.agents.finn.analyzers import FinancialCalculator, TransactionNormalizer
from src.agents.finn.data_provider import GatewayFinancialDataProvider
from src.agents.finn.schemas import AnalysisPeriod, TransactionDirection
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName


def _identity(role: DashboardRole, scope: DataScope) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id="req-p4-audit",
        authorized_scope=scope,
    )


# 1. DEFECT-P4-01 Remediation: Rolling 30-day, 90-day, calendar-month, and zero-duration periods
@pytest.mark.parametrize(
    ("start", "end", "label", "duration_days", "spend", "expected_daily"),
    [
        # Rolling 30-day period
        (
            datetime(2026, 11, 12, 12, 0, 0, tzinfo=UTC),
            datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC),
            "last_30_days",
            30,
            "-300.00",
            "10.00",
        ),
        # Rolling 90-day period
        (
            datetime(2026, 9, 13, 12, 0, 0, tzinfo=UTC),
            datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC),
            "last_90_days",
            90,
            "-900.00",
            "10.00",
        ),
        # Calendar month (Nov 2026 = 30 days)
        (
            datetime(2026, 11, 1, 0, 0, 0, tzinfo=UTC),
            datetime(2026, 11, 30, 23, 59, 59, tzinfo=UTC),
            "nov_2026",
            None,
            "-300.00",
            "10.00",
        ),
        # Same-day / zero-duration edge case (clamped to 1 day, no division by zero)
        (
            datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC),
            datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC),
            "same_day",
            None,
            "-50.00",
            "50.00",
        ),
    ],
)
def test_remediation_average_daily_spending_durations(
    start: datetime,
    end: datetime,
    label: str,
    duration_days: int | None,
    spend: str,
    expected_daily: str,
) -> None:
    normalizer = TransactionNormalizer()
    calc = FinancialCalculator()
    period = AnalysisPeriod(start=start, end=end, label=label, duration_days=duration_days)
    settled, _, _ = normalizer.normalize(
        [
            {
                "transaction_id": "d1",
                "amount": spend,
                "currency": "USD",
                "category": "groceries",
                "timestamp": end.isoformat(),
                "status": "settled",
            }
        ]
    )
    metrics, _, _ = calc.compute_kpis(transactions=settled, currency="USD", period=period)
    by_name = {m.name: m.value for m in metrics}
    assert by_name["average_daily_spending"] == expected_daily


# 1b. NORM-MED-01 & NORM-LOW-01 Remediation: Negative amounts, directions, zero, missing
def test_remediation_direction_and_amount_normalization_matrix() -> None:
    normalizer = TransactionNormalizer()
    now_iso = "2026-12-12T12:00:00Z"
    settled, _, limits = normalizer.normalize(
        [
            # Contradictory: negative amount + explicit credit -> REJECTED
            {
                "transaction_id": "bad-neg-credit",
                "amount": "-250.00",
                "currency": "USD",
                "direction": "credit",
                "category": "income",
                "timestamp": now_iso,
                "status": "settled",
            },
            # Valid: negative amount + explicit debit -> DEBIT 40.00
            {
                "transaction_id": "ok-neg-debit",
                "amount": "-40.00",
                "currency": "USD",
                "direction": "debit",
                "category": "dining",
                "timestamp": now_iso,
                "status": "settled",
            },
            # Valid: positive amount + explicit credit -> CREDIT 500.00
            {
                "transaction_id": "ok-pos-credit",
                "amount": "500.00",
                "currency": "USD",
                "direction": "credit",
                "category": "refund",
                "timestamp": now_iso,
                "status": "settled",
            },
            # Valid: positive amount + explicit debit -> DEBIT 60.00
            {
                "transaction_id": "ok-pos-debit",
                "amount": "60.00",
                "currency": "USD",
                "direction": "debit",
                "category": "groceries",
                "timestamp": now_iso,
                "status": "settled",
            },
            # Valid: zero amount
            {
                "transaction_id": "ok-zero",
                "amount": "0.00",
                "currency": "USD",
                "direction": "debit",
                "category": "other",
                "timestamp": now_iso,
                "status": "settled",
            },
            # Missing direction (NORM-LOW-01): positive income -> CREDIT 100.00
            {
                "transaction_id": "no-dir-income",
                "amount": "100.00",
                "currency": "USD",
                "category": "income",
                "timestamp": now_iso,
                "status": "settled",
            },
            # Missing direction (NORM-LOW-01): positive non-income -> DEBIT 25.00
            {
                "transaction_id": "no-dir-spend",
                "amount": "25.00",
                "currency": "USD",
                "category": "groceries",
                "timestamp": now_iso,
                "status": "settled",
            },
            # Missing / invalid amount -> excluded
            {
                "transaction_id": "bad-missing-amt",
                "amount": None,
                "currency": "USD",
                "direction": "debit",
                "category": "groceries",
                "timestamp": now_iso,
                "status": "settled",
            },
        ]
    )
    by_id = {tx.transaction_id: tx for tx in settled}
    assert "bad-neg-credit" not in by_id
    assert "bad-missing-amt" not in by_id
    assert any("bad-neg-credit" in lim and "contradictory negative amount" in lim for lim in limits)
    assert by_id["ok-neg-debit"].direction == TransactionDirection.DEBIT
    assert by_id["ok-neg-debit"].amount == Decimal("40.00")
    assert by_id["ok-pos-credit"].direction == TransactionDirection.CREDIT
    assert by_id["ok-pos-credit"].amount == Decimal("500.00")
    assert by_id["ok-pos-debit"].direction == TransactionDirection.DEBIT
    assert by_id["ok-pos-debit"].amount == Decimal("60.00")
    assert by_id["ok-zero"].amount == Decimal("0.00")
    assert by_id["no-dir-income"].direction == TransactionDirection.CREDIT
    assert by_id["no-dir-spend"].direction == TransactionDirection.DEBIT


# 2. Date boundaries: exact boundary inclusivity, leap year, year-end, timezone conversion
def test_audit_date_boundaries_leap_year_year_end_and_timezones() -> None:
    normalizer = TransactionNormalizer()
    # Leap year Feb 29, 2024 + timezone-aware non-UTC (+05:30) + year-end boundary
    settled, _, limits = normalizer.normalize(
        [
            {
                "transaction_id": "leap-1",
                "amount": "-100.00",
                "currency": "USD",
                "category": "utilities",
                "timestamp": "2024-02-29T23:30:00+00:00",
                "status": "settled",
            },
            {
                "transaction_id": "tz-1",
                "amount": "-50.00",
                "currency": "USD",
                "category": "dining",
                # 2026-01-01T02:00:00+05:30 == 2025-12-31T20:30:00Z (year-end UTC!)
                "timestamp": "2026-01-01T02:00:00+05:30",
                "status": "settled",
            },
        ]
    )
    assert limits == []
    assert len(settled) == 2
    assert settled[0].occurred_at == datetime(2024, 2, 29, 23, 30, 0, tzinfo=UTC)
    assert settled[1].occurred_at == datetime(2025, 12, 31, 20, 30, 0, tzinfo=UTC)


# 3. Exact boundary placement between current and previous period (no double-counting)
async def test_audit_exact_period_boundary_not_double_counted() -> None:
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    boundary = now - timedelta(days=30)

    class _BoundaryProvider:
        data_source = "synthetic_fixture"
        is_mock = True

        async def fetch_accounts(self, **kwargs: object) -> list[dict[str, Any]]:
            _ = kwargs
            return []

        async def fetch_transactions(self, **kwargs: object) -> list[dict[str, Any]]:
            _ = kwargs
            return [
                {
                    "transaction_id": "at-boundary",
                    "amount": "-100.00",
                    "currency": "USD",
                    "category": "groceries",
                    "timestamp": boundary.isoformat(),
                    "status": "settled",
                }
            ]

    engine = PermissionEngine(audit_service=AuditService())
    finn = FinnAgent(
        permission_engine=engine,
        data_provider=_BoundaryProvider(),  # type: ignore[arg-type]
        reference_now=now,
    )
    admin_id = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    ctx = await engine.authorize_agent(identity=admin_id, agent=AgentName.FINN)
    resp = await finn.analyze(
        identity=admin_id,
        agent_ctx=ctx,
        query="Compare spending",
        customer_id=uuid4(),
        period_days=30,
    )
    by_name = {m.name: m.value for m in resp.metrics}
    # Transaction at exact boundary goes into current period, NOT previous period
    assert by_name["total_debits"] == "100.00"
    assert by_name["transaction_count"] == "1"
    assert "period_over_period_spending_change_pct" not in by_name


# 4. Negative amount + explicit direction does not double-negate
def test_audit_negative_amount_with_debit_direction_no_double_negation() -> None:
    normalizer = TransactionNormalizer()
    settled, _, _ = normalizer.normalize(
        [
            {
                "transaction_id": "neg-debit",
                "amount": "-42.50",
                "currency": "USD",
                "direction": "debit",
                "category": "dining",
                "timestamp": "2026-12-10T10:00:00Z",
                "status": "settled",
            }
        ]
    )
    assert len(settled) == 1
    assert settled[0].direction == TransactionDirection.DEBIT
    assert settled[0].amount == Decimal("42.50")


# 5. Customer & Unassigned roles denied at PermissionEngine before FINN data access
@pytest.mark.parametrize(
    ("role", "scope"),
    [
        (DashboardRole.CUSTOMER, DataScope.NONE),
        (DashboardRole.UNASSIGNED, DataScope.NONE),
    ],
)
async def test_audit_customer_and_unassigned_denied_finn(
    role: DashboardRole, scope: DataScope
) -> None:
    engine = PermissionEngine(audit_service=AuditService())
    identity = _identity(role, scope)
    with pytest.raises(AuthorizationError):
        await engine.authorize_agent(identity=identity, agent=AgentName.FINN)


# 6. Direct GatewayFinancialDataProvider cannot be bypassed with spoofed scope
async def test_audit_spoofed_scope_cannot_bypass_gateway() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    provider = GatewayFinancialDataProvider(permission_engine=engine)
    biz_id = _identity(DashboardRole.BUSINESS_ANALYST, DataScope.BUSINESS_SCOPE)
    spoofed_ctx = AgentExecutionContext(
        agent=AgentName.FINN,
        effective_scope=DataScope.ADMIN_SCOPE,
        issued_by="nexus_orchestrator",
    )
    with pytest.raises(AuthorizationError) as exc_info:
        await provider.fetch_accounts(
            identity=biz_id,
            agent_ctx=spoofed_ctx,
            customer_ids=(uuid4(),),
        )
    assert exc_info.value.error_code == "agent_context_mismatch"


# 7. Unrelated / invalid Gemini response cannot fabricate metrics
async def test_audit_invalid_gemini_response_does_not_fabricate_numbers() -> None:
    class _WeirdLLM:
        async def generate_structured(
            self, *, model: str, system_prompt: str, user_prompt: str, schema: type[Any]
        ) -> Any:
            _ = (model, system_prompt, user_prompt, schema)
            return {"total_debits": "999999.99"}  # invalid non-schema output

    class _EmptyProvider:
        data_source = "synthetic_fixture"
        is_mock = True

        async def fetch_accounts(self, **kwargs: object) -> list[dict[str, Any]]:
            _ = kwargs
            return []

        async def fetch_transactions(self, **kwargs: object) -> list[dict[str, Any]]:
            _ = kwargs
            return []

    engine = PermissionEngine(audit_service=AuditService())
    finn = FinnAgent(
        permission_engine=engine,
        data_provider=_EmptyProvider(),  # type: ignore[arg-type]
    )
    finn._classifier._llm_client = _WeirdLLM()
    admin_id = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
    ctx = await engine.authorize_agent(identity=admin_id, agent=AgentName.FINN)
    resp = await finn.analyze(
        identity=admin_id,
        agent_ctx=ctx,
        query="Summarize overall financial health",
        customer_id=uuid4(),
    )
    assert resp.metrics == []
    assert resp.confidence == 0.0
    assert resp.is_mock is True
