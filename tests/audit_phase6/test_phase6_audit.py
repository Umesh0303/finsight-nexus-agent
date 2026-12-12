"""Independent Phase 6 ATLAS security, calculation, and NEXUS audit tests."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from src.agents.atlas.agent import AtlasAgent
from src.agents.atlas.analyzers import AtlasBusinessAnalyzer
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
from src.audit.service import AuditService
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName, TaskStatus


# 1. Audit Defect Reproduction: total_settled_revenue mixes current + previous period
def test_audit_defect_period_revenue_mismatch_in_granular_analyzer() -> None:
    analyzer = AtlasBusinessAnalyzer()
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    current_start = now - timedelta(days=30)
    previous_start = current_start - timedelta(days=30)

    _, metrics, comp, _, _ = analyzer.analyze_merchant_transactions(
        [
            {
                "transaction_id": "curr-1",
                "merchant_id": "mA",
                "amount": "200.00",
                "currency": "USD",
                "status": "settled",
                "timestamp": (now - timedelta(days=5)).isoformat(),
            },
            {
                "transaction_id": "prev-1",
                "merchant_id": "mA",
                "amount": "100.00",
                "currency": "USD",
                "status": "settled",
                "timestamp": (now - timedelta(days=35)).isoformat(),
            },
        ],
        current_start=current_start,
        current_end=now,
        previous_start=previous_start,
        period_label="last_30_days",
    )
    by_name = {m.name: m.value for m in metrics}
    assert comp is not None
    # total_settled_revenue is labeled period='last_30_days', so it should equal
    # comp.current_revenue (200.00), not 300.00 (current + previous combined).
    assert Decimal(by_name["total_settled_revenue"]) == comp.current_revenue, (
        f"DEFECT-P6-01: total_settled_revenue={by_name['total_settled_revenue']} "
        f"for period='last_30_days' does not match current_revenue={comp.current_revenue}."
    )


# 2. Audit Defect Reproduction: Rollup analyzer assumes 100% success_rate without evidence
def test_audit_defect_rollup_assumes_100_pct_success_without_status_data() -> None:
    analyzer = AtlasBusinessAnalyzer()
    rankings, _, _ = analyzer.analyze_merchant_rollups(
        [
            {
                "merchant_id": "m1",
                "merchant_name": "Merchant 1",
                "category": "retail",
                "total_volume": "1000.00",
                "tx_count": 10,
            }
        ]
    )
    assert len(rankings) == 1
    assert rankings[0].success_rate_pct is None, (
        f"DEFECT-P6-02: Rollup analyzer fabricated success_rate_pct={rankings[0].success_rate_pct} "
        "when settled/failed counts were not present in input."
    )

    # Rollups WITH explicit status breakdown compute genuine settled & success metrics
    rankings_with_status, _, limits_with_status = analyzer.analyze_merchant_rollups(
        [
            {
                "merchant_id": "m2",
                "merchant_name": "Merchant 2",
                "category": "retail",
                "total_volume": "1000.00",
                "tx_count": 10,
                "settled_count": 8,
                "settled_revenue": "800.00",
            }
        ]
    )
    assert rankings_with_status[0].settled_count == 8
    assert rankings_with_status[0].settled_revenue == Decimal("800.00")
    assert rankings_with_status[0].success_rate_pct == Decimal("80.00")
    assert not any("unavailable" in lim for lim in limits_with_status)


# 3. CALC-LOW-01: Duplicate & conflicting rollup rows
def test_remediation_duplicate_and_conflicting_rollup_rows() -> None:
    analyzer = AtlasBusinessAnalyzer()
    rankings, metrics, limits = analyzer.analyze_merchant_rollups(
        [
            {
                "merchant_id": "m1",
                "merchant_name": "M1",
                "category": "retail",
                "total_volume": "100.00",
                "tx_count": 2,
            },
            # Exact duplicate
            {
                "merchant_id": "m1",
                "merchant_name": "M1",
                "category": "retail",
                "total_volume": "100.00",
                "tx_count": 2,
            },
            # Conflicting duplicate for m1
            {
                "merchant_id": "m1",
                "merchant_name": "M1",
                "category": "retail",
                "total_volume": "999.00",
                "tx_count": 9,
            },
        ]
    )
    assert len(rankings) == 1
    assert {m.name: m.value for m in metrics}["total_merchant_volume"] == "100.00"
    assert any("Deduplicated 1 identical merchant" in lim for lim in limits)
    assert any("Excluded 1 conflicting duplicate merchant" in lim for lim in limits)

    segs, seg_limits = analyzer.analyze_segments(
        [
            {"segment_name": "vip", "customer_count": 10, "avg_spend": "500.00"},
            {"segment_name": "vip", "customer_count": 10, "avg_spend": "500.00"},
            {"segment_name": "vip", "customer_count": 99, "avg_spend": "10.00"},
        ]
    )
    assert len(segs) == 1
    assert any("Deduplicated 1 identical customer segment" in lim for lim in seg_limits)
    assert any("Excluded 1 conflicting duplicate customer segment" in lim for lim in seg_limits)


# 4. CLF-LOW-01: Intent precedence & unsupported rollup intent limitation
async def test_remediation_intent_precedence_and_rollup_limitation() -> None:
    from src.agents.atlas.classifier import BusinessIntentClassifier
    from src.agents.atlas.schemas import BusinessIntent

    clf = BusinessIntentClassifier()
    assert await clf.classify("Compare merchant revenue") == BusinessIntent.REVENUE_ANALYSIS
    assert await clf.classify("Show merchant revenue") == BusinessIntent.REVENUE_ANALYSIS
    assert await clf.classify("Compare merchant performance") == BusinessIntent.MERCHANT_COMPARISON
    assert await clf.classify("Analyze revenue trends") == BusinessIntent.BUSINESS_TRENDS

    engine = PermissionEngine(audit_service=AuditService())
    atlas = AtlasAgent(permission_engine=engine)
    biz_id = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.BUSINESS_ANALYST,
        account_status="active",
        request_id="req-p6-clf",
        authorized_scope=DataScope.BUSINESS_SCOPE,
    )
    ctx = await engine.authorize_agent(identity=biz_id, agent=AgentName.ATLAS)
    resp = await atlas.analyze(
        identity=biz_id,
        agent_ctx=ctx,
        query="What is our transaction success rate?",
    )
    assert resp.intent == BusinessIntent.TRANSACTION_SUCCESS_RATE
    assert any(
        "requires transaction-status or multi-period data" in lim for lim in resp.limitations
    )


# 5. Audit Verification: ATLAS failure in NEXUS produces safe partial result
async def test_audit_atlas_failure_does_not_corrupt_finn() -> None:
    class _BrokenAtlasProvider:
        data_source = "broken"
        is_mock = True

        async def fetch_merchant_analytics(self, **kwargs: object) -> list[dict[str, object]]:
            _ = kwargs
            await asyncio.sleep(0.5)
            return []

        async def fetch_customer_segmentation(self, **kwargs: object) -> list[dict[str, object]]:
            _ = kwargs
            return []

    class _OkFinn:
        @property
        def agent_name(self) -> str:
            return AgentName.FINN.value

        async def execute(
            self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
        ) -> SubAgentResponse:
            _ = (task, agent_ctx)
            return SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="success",
                findings=["[MOCK] FINN ok"],
                evidence_references=["mock://finn/1"],
                confidence=0.85,
                is_mock=True,
            )

    engine = PermissionEngine(audit_service=AuditService())
    atlas = AtlasAgent(
        permission_engine=engine,
        data_provider=_BrokenAtlasProvider(),  # type: ignore[arg-type]
    )
    orch = NexusOrchestrator(
        permission_engine=engine,
        adapters={AgentName.FINN: _OkFinn(), AgentName.ATLAS: atlas},
        timeout_seconds=0.05,
    )
    biz_id = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.BUSINESS_ANALYST,
        account_status="active",
        request_id="req-p6-audit",
        authorized_scope=DataScope.BUSINESS_SCOPE,
    )
    status, _, result, _ = await orch.run_task(
        task_id=uuid4(),
        identity=biz_id,
        query="Analyze spending and merchant performance",
        customer_id=uuid4(),
    )
    assert status == TaskStatus.COMPLETED
    assert result is not None
    assert result.partial_success is True
    assert any(f["source_agent"] == "finn" for f in result.findings)
