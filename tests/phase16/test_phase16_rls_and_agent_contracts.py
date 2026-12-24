"""Phase 16.1 offline & static-SQL security tests.

NOTE: These are offline/mocked unit and static-SQL tests. They verify local NEXUS
RBAC, fail-closed identity/scope enforcement, agent contracts, and SQL draft invariants.
They do NOT verify live PostgreSQL RLS execution (see PHASE16_SECURITY_TEST_PLAN.md).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from src.agents.finn.agent import FinnAgent
from src.agents.finn.analyzers import AccountAnalyzer
from src.agents.sherlock.detectors import AnomalyDetector
from src.api.exceptions import AuthorizationError
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.db import PostgresDatabase
from src.data_access.live_tool_fetchers import PostgresReadOnlyToolSource
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, IdentityContext, UserProfileRecord
from src.identity.resolver import IdentityService
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName
from src.tools.gateway import ApprovedToolGateway


def _identity(
    *,
    role: DashboardRole,
    account_status: str = "active",
    customer_id: str | None = None,
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status=account_status,
        request_id="req-p16-sec",
        authorized_scope=ROLE_TO_SCOPE[role],
        customer_id=customer_id,
    )


def test_finn_account_analyzer_does_not_invent_balances_when_missing() -> None:
    analyzer = AccountAnalyzer()
    summary, limitations = analyzer.analyze(
        [
            {
                "account_id": "ACC-1001",
                "customer_id": "CUST-1001",
                "account_type": "savings",
                "branch_city": "Mumbai",
                "open_date": "2024-01-15",
                "currency": "INR",
                "status": "active",
            }
        ]
    )
    assert summary.account_count == 1
    assert summary.total_balance_by_currency == {}
    assert summary.balances_by_type == {}
    assert summary.statuses == {"active": 1}
    assert any("not stored on public.accounts" in lim for lim in limitations)


@pytest.mark.asyncio
async def test_finn_agent_reports_metadata_summary_without_inventing_balance() -> None:
    class _MetaOnlyProvider:
        data_source = "supabase_rls"
        is_mock = False

        async def fetch_accounts(self, **_kwargs: object) -> list[dict[str, object]]:
            return [
                {
                    "account_id": "ACC-1001",
                    "customer_id": "CUST-1001",
                    "account_type": "savings",
                    "currency": "INR",
                    "status": "active",
                }
            ]

        async def fetch_transactions(self, **_kwargs: object) -> list[dict[str, object]]:
            return []

    perm = PermissionEngine(audit_service=AuditService())
    agent = FinnAgent(permission_engine=perm, data_provider=_MetaOnlyProvider())  # type: ignore[arg-type]
    identity = _identity(role=DashboardRole.ADMIN, customer_id="CUST-1001")
    ctx = AgentExecutionContext(
        agent=AgentName.FINN,
        effective_scope=identity.authorized_scope,
        issued_by="nexus_orchestrator",
    )
    res = await agent.analyze(
        identity=identity,
        agent_ctx=ctx,
        query="Summarize accounts",
        customer_id=uuid4(),
    )
    assert res.status == "success"
    assert any(f.title == "Account Metadata Summary" for f in res.findings)
    assert not any("total balance" in f.summary.lower() for f in res.findings)


def test_sherlock_detector_maps_actual_fraud_alerts_columns() -> None:
    detector = AnomalyDetector()
    signals, _limits = detector.detect(
        transactions=[],
        alerts=[
            {
                "alert_id": "ALT-9001",
                "customer_id": "CUST-1001",
                "transaction_id": "TXN-5001",
                "fraud_type": "account_takeover",
                "rule_triggered": "R_IMPOSSIBLE_TRAVEL",
                "alert_status": "investigating",
                "loss_amount_inr": "75000.00",
                "alert_date": "2026-12-01T10:00:00Z",
            }
        ],
        baseline_cutoff=None,  # type: ignore[arg-type]
        data_source="supabase_rls",
    )
    assert len(signals) == 1
    sig = signals[0]
    assert sig.indicator_id == "alert-ALT-9001"
    assert sig.indicator_type == "alert:account_takeover"
    assert sig.severity == "high"
    assert "investigating" in sig.description
    assert sig.related_tx_ids == ["TXN-5001"]


@pytest.mark.asyncio
async def test_phase16_offline_rbac_customer_isolation_and_inactive_denial() -> None:
    """Offline RBAC checks for Customer A/B isolation, Analyst/Admin/Unassigned, Inactive."""
    perm = PermissionEngine(audit_service=AuditService())
    db = PostgresDatabase(Settings(_env_file=None, database_url="postgresql://u:p@localhost:5432/db"))

    # 1. Customer A cannot read Customer B's records (and Customer role denied DB tools)
    cust_a = _identity(role=DashboardRole.CUSTOMER, customer_id="CUST-A")
    source_cust = PostgresReadOnlyToolSource(db, identity=cust_a)
    with pytest.raises(PermissionError, match="not permitted"):
        await source_cust.fetch_accounts(("CUST-B",), ("account_id", "currency"))

    # 2. Customer cannot invoke SHERLOCK / fraud alerts
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=cust_a, agent=AgentName.SHERLOCK)

    # 3. Business Analyst denied SHERLOCK and FINN (raw financial tables)
    biz = _identity(role=DashboardRole.BUSINESS_ANALYST)
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=biz, agent=AgentName.SHERLOCK)
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=biz, agent=AgentName.FINN)

    # 4. Unassigned user cannot read financial records
    unassigned = _identity(role=DashboardRole.UNASSIGNED)
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=unassigned, agent=AgentName.NEXUS)

    # 5 & 6. Admin allowed; Risk Analyst allowed SHERLOCK, denied ATLAS and FINN
    risk = _identity(role=DashboardRole.RISK_ANALYST)
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=risk, agent=AgentName.ATLAS)
    with pytest.raises(AuthorizationError):
        await perm.authorize_agent(identity=risk, agent=AgentName.FINN)
    risk_ctx = await perm.authorize_agent(identity=risk, agent=AgentName.SHERLOCK)
    assert risk_ctx.effective_scope.value == "risk_scope"
    admin = _identity(role=DashboardRole.ADMIN)
    admin_ctx = await perm.authorize_agent(identity=admin, agent=AgentName.ATLAS)
    assert admin_ctx.effective_scope.value == "admin_scope"

    # 7. Inactive profiles fail closed in IdentityService and PostgresReadOnlyToolSource
    inactive_source = PostgresReadOnlyToolSource(
        db, identity=_identity(role=DashboardRole.ADMIN, account_status="suspended")
    )
    with pytest.raises(PermissionError, match="not active"):
        await inactive_source.fetch_accounts(("CUST-A",), ("account_id",))

    class _Verifier:
        def verify(self, _tok: str) -> Any:
            from src.identity.models import VerifiedTokenClaims

            return VerifiedTokenClaims(
                user_id=uuid4(),
                issuer="https://example.supabase.co/auth/v1",
                audience="authenticated",
                expires_at=9999999999,
                algorithm="ES256",
            )

    class _InactiveStore:
        async def get_user_profile(self, *, user_id: Any, user_jwt: str) -> UserProfileRecord:
            _ = user_jwt
            return UserProfileRecord(
                user_id=user_id, role="customer", account_status="disabled", customer_id="CUST-A"
            )

    svc = IdentityService(
        settings=Settings(_env_file=None),
        jwt_verifier=_Verifier(),  # type: ignore[arg-type]
        profile_store=_InactiveStore(),
        audit_service=AuditService(),
    )
    with pytest.raises(AuthorizationError, match="not active"):
        await svc.resolve_identity(token="tok", request_id="req-inactive")

    _ = ApprovedToolGateway  # keep import verified


def test_phase16_rls_migration_and_rollback_drafts_security_invariants() -> None:
    """Static SQL verification for all 10 Phase 16.1 security & migration-safety invariants."""
    mig = Path("PHASE16_RLS_MIGRATION_DRAFT.sql").read_text(encoding="utf-8")
    rb = Path("PHASE16_RLS_ROLLBACK_DRAFT.sql").read_text(encoding="utf-8")

    non_comment_mig = "\n".join(
        line for line in mig.splitlines() if not line.lstrip().startswith("--")
    )
    non_comment_rb = "\n".join(
        line for line in rb.splitlines() if not line.lstrip().startswith("--")
    )

    # No service_role, BYPASSRLS, FORCE ROW LEVEL SECURITY, or RAISE NOTICE on write grants
    assert "service_role" not in non_comment_mig
    assert "BYPASSRLS" not in non_comment_mig.upper()
    assert "FORCE ROW LEVEL SECURITY" not in non_comment_mig.upper()
    assert "RAISE NOTICE" not in non_comment_mig.upper()

    # 1 & 2. Table, column, and inherited-role write preflight aborts via RAISE EXCEPTION
    assert "information_schema.table_privileges" in non_comment_mig
    assert "information_schema.column_privileges" in non_comment_mig
    assert "pg_catalog.pg_auth_members" in non_comment_mig
    assert "'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'" in non_comment_mig
    assert "('INSERT', 'UPDATE', 'REFERENCES')" in non_comment_mig
    assert "v_table_write_count > 0" in non_comment_mig
    assert "v_col_write_count > 0" in non_comment_mig

    # 3, 4, 5, 6. Normalized policy validation (unexpected, wrong-table, cmd/roles/qual)
    assert "pg_catalog.pg_policies" in non_comment_mig
    assert "v_unexpected_count > 0" in non_comment_mig
    assert "v_wrong_table_count > 0" in non_comment_mig
    assert "v_mismatch_count > 0" in non_comment_mig
    assert "np.cmd <> 'SELECT'" in non_comment_mig
    assert "np.permissive <> 'PERMISSIVE'" in non_comment_mig
    assert "np.roles <> ARRAY['authenticated']::name[]" in non_comment_mig
    assert "np.with_check IS NOT NULL" in non_comment_mig
    assert "RAISE EXCEPTION" in non_comment_mig
    assert "CREATE POLICY" in non_comment_mig
    assert "ON public.profiles" not in non_comment_mig

    # Risk Analyst explicitly DENIED in Phase 16.5
    assert "np.norm_qual LIKE '%risk_analyst%'" in non_comment_mig

    # Read-only DML/REFERENCES/TRIGGER revocations and SELECT grants on all 5 tables
    for tbl in ("customers", "accounts", "transactions", "fraud_alerts", "merchants"):
        assert f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;" in non_comment_mig
        assert (
            "REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER\n"
            f"    ON public.{tbl} FROM PUBLIC, anon, authenticated;"
        ) in non_comment_mig
        assert f"GRANT SELECT ON public.{tbl} TO authenticated;" in non_comment_mig
    for stmt in (
        "REVOKE SELECT ON public.customers FROM PUBLIC, anon;",
        "REVOKE SELECT ON public.accounts FROM PUBLIC, anon;",
        "REVOKE SELECT ON public.transactions FROM PUBLIC, anon;",
        "REVOKE SELECT ON public.fraud_alerts FROM PUBLIC, anon;",
        "REVOKE SELECT ON public.merchants FROM PUBLIC, anon;",
    ):
        assert stmt in non_comment_mig

    # Customer, Risk Analyst, Unassigned denied everywhere; Admin & BA only as approved
    assert "p_customers_own_select" not in non_comment_mig
    assert "p_customers_admin_select" in non_comment_mig
    assert "p_accounts_own_select" not in non_comment_mig
    assert "p_accounts_admin_select" in non_comment_mig
    assert "p_transactions_own_select" not in non_comment_mig
    assert "p_transactions_admin_select" in non_comment_mig
    assert "p_fraud_alerts_admin_select" in non_comment_mig
    assert "p_merchants_active_roles_select" in non_comment_mig
    assert "p_role.role::text = 'business_analyst'" in non_comment_mig or (
        "p.role::text = 'business_analyst'" in non_comment_mig
    )
    assert "'business_analyst', 'customer'" not in non_comment_mig
    assert "'risk_analyst', 'business_analyst', 'customer'" not in non_comment_mig

    # Rollback has zero CASCADE and drops all 5 policies explicitly
    assert "CASCADE" not in non_comment_rb.upper()
    assert "DROP POLICY IF EXISTS p_fraud_alerts_admin_select ON public.fraud_alerts;" in rb


def test_phase16_supabase_readonly_audit_sql_contains_no_writes() -> None:
    """Verify PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql is strictly SELECT-only."""
    audit_sql = Path("PHASE16_SUPABASE_READONLY_PRIVILEGE_AUDIT.sql").read_text(encoding="utf-8")
    non_comment = "\n".join(
        line for line in audit_sql.splitlines() if not line.lstrip().startswith("--")
    ).upper()
    for forbidden in (
        "INSERT ",
        "UPDATE ",
        "DELETE ",
        "TRUNCATE ",
        "ALTER ",
        "CREATE ",
        "DROP ",
        "GRANT ",
        "REVOKE ",
        "SET ROLE",
    ):
        assert forbidden not in non_comment
