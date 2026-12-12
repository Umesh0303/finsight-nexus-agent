"""Phase 5 SHERLOCK security, scoring, duplicate, and timezone remediation tests."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.sherlock.detectors import AnomalyDetector, DetectedSignal, DetectorThresholds
from src.agents.sherlock.risk_scorer import RiskScorer
from src.agents.sherlock.schemas import RiskTier
from src.audit.service import AuditService
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName, TaskStatus


# 1. DEFECT-P5-02: Four low-value coffee purchases must not inflate to HIGH (100.00)
def test_remediation_four_coffees_do_not_inflate_to_high() -> None:
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=30)
    detector = AnomalyDetector()
    scorer = RiskScorer()

    txs, _, _ = detector.normalize_transactions(
        [
            {
                "transaction_id": "base-1",
                "merchant_id": "grocer",
                "amount": "-50.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=40)).isoformat(),
            },
            *[
                {
                    "transaction_id": f"coffee-{i}",
                    "merchant_id": "new_coffee_shop",
                    "amount": "-5.00",
                    "currency": "USD",
                    "timestamp": (now - timedelta(days=1))
                    .replace(hour=2, minute=10 + i * 5)
                    .isoformat(),
                }
                for i in range(4)
            ],
        ]
    )
    signals, _ = detector.detect(
        transactions=txs, alerts=[], baseline_cutoff=cutoff, data_source="audit"
    )
    _, assessment = scorer.score(signals)
    assert assessment.risk_score < Decimal("75.00")
    assert assessment.risk_tier != RiskTier.HIGH


def test_remediation_per_type_caps_and_legitimate_high_risk() -> None:
    scorer = RiskScorer()

    # Repeated unusual_timing alone cannot exceed cap (10.00)
    timing_only = [
        DetectedSignal(
            indicator_id=f"time-{i}",
            indicator_type="unusual_timing",
            severity="low",
            description="off hours",
            evidence_refs=["sherlock://t/1"],
            related_tx_ids=[f"t{i}"],
        )
        for i in range(5)
    ]
    _, timing_assess = scorer.score(timing_only)
    assert timing_assess.risk_score == Decimal("10.00")
    assert timing_assess.risk_tier == RiskTier.LOW

    # Genuinely distinct high-risk combination reaches HIGH (>= 75.00)
    distinct_high = [
        DetectedSignal(
            indicator_id="amt-1",
            indicator_type="unusual_amount",
            severity="high",
            description="large tx",
            evidence_refs=["sherlock://t/1"],
            related_tx_ids=["t1"],
        ),
        DetectedSignal(
            indicator_id="vel-1",
            indicator_type="high_velocity",
            severity="medium",
            description="burst",
            evidence_refs=["sherlock://t/1"],
            related_tx_ids=["t1"],
        ),
        DetectedSignal(
            indicator_id="merch-1",
            indicator_type="new_or_unusual_merchant",
            severity="low",
            description="new merchant",
            evidence_refs=["sherlock://t/1"],
            related_tx_ids=["t1"],
        ),
    ]
    _, high_assess = scorer.score(distinct_high)
    # 30 + 25 + 12 + 15 (high correlation bonus) = 82.00
    assert high_assess.risk_score == Decimal("82.00")
    assert high_assess.risk_tier == RiskTier.HIGH


# 2. DEFECT-P5-01: Duplicate IDs, conflicting attributes, cross-window replays, missing IDs
def test_remediation_duplicate_ids_and_velocity_dedup() -> None:
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=30)
    detector = AnomalyDetector(
        thresholds=DetectorThresholds(velocity_window_minutes=60, velocity_max_count=2)
    )
    dup_signals: list[DetectedSignal] = []

    txs, _, limits = detector.normalize_transactions(
        [
            # Baseline tx replayed in recent feed with conflicting amount
            {
                "transaction_id": "tx-replay",
                "merchant_id": "grocer",
                "amount": "-50.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=40)).isoformat(),
            },
            {
                "transaction_id": "tx-replay",
                "merchant_id": "grocer",
                "amount": "-999.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=1)).isoformat(),
            },
            # Exact duplicate ID in recent window (must NOT inflate velocity above 2)
            {
                "transaction_id": "tx-exact",
                "merchant_id": "cafe",
                "amount": "-10.00",
                "currency": "USD",
                "timestamp": (now - timedelta(hours=2)).isoformat(),
            },
            {
                "transaction_id": "tx-exact",
                "merchant_id": "cafe",
                "amount": "-10.00",
                "currency": "USD",
                "timestamp": (now - timedelta(hours=2)).isoformat(),
            },
            # Distinct transaction without ID (retained as distinct, limitation recorded)
            {
                "transaction_id": "",
                "merchant_id": "bookshop",
                "amount": "-20.00",
                "currency": "USD",
                "timestamp": (now - timedelta(hours=1, minutes=45)).isoformat(),
            },
        ],
        duplicate_signals_out=dup_signals,
        data_source="audit",
    )
    assert len(txs) == 3  # tx-replay (1st), tx-exact (1st), anon-row
    assert any("conflicting duplicate" in lim.lower() for lim in limits)
    assert any("deduplicated 1 repeated" in lim.lower() for lim in limits)
    assert any("lacked an explicit transaction_id" in lim for lim in limits)
    assert {s.indicator_id for s in dup_signals} == {
        "dup-conflict-tx-replay",
        "dup-id-tx-exact",
    }

    signals, _ = detector.detect(
        transactions=txs,
        alerts=[],
        baseline_cutoff=cutoff,
        data_source="audit",
        duplicate_signals=dup_signals,
    )
    # Only 2 distinct recent transactions (tx-exact + anon-row) -> NOT > velocity_max_count=2
    assert "high_velocity" not in {s.indicator_type for s in signals}


# 3. DET-LOW-01: Historical-only dataset does not compare against itself
def test_remediation_historical_only_dataset_skips_recent_checks() -> None:
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=30)
    detector = AnomalyDetector()

    txs, _, _ = detector.normalize_transactions(
        [
            {
                "transaction_id": "old-1",
                "merchant_id": "grocer",
                "amount": "-50.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=45)).isoformat(),
            },
            {
                "transaction_id": "old-2",
                "merchant_id": "electronics",
                "amount": "-1500.00",
                "currency": "USD",
                "timestamp": (now - timedelta(days=40)).isoformat(),
            },
        ]
    )
    signals, limits = detector.detect(
        transactions=txs, alerts=[], baseline_cutoff=cutoff, data_source="audit"
    )
    assert signals == []
    assert any(
        "no transactions found in the recent analysis window" in lim.lower() for lim in limits
    )


# 4. TIME-LOW-01: Timezone-aware local hour vs naive timestamp handling
def test_remediation_timezone_aware_and_naive_timestamps() -> None:
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=30)
    detector = AnomalyDetector()

    txs, _, norm_limits = detector.normalize_transactions(
        [
            # 10:00+05:30 = 04:30 UTC, but 10:00 local -> NOT off-hours
            {
                "transaction_id": "ist-morning",
                "merchant_id": "grocer",
                "amount": "-20.00",
                "currency": "USD",
                "timestamp": "2026-12-12T10:00:00+05:30",
            },
            # 01:30-05:00 = 06:30 UTC, but 01:30 local -> IS off-hours
            {
                "transaction_id": "est-night",
                "merchant_id": "grocer",
                "amount": "-20.00",
                "currency": "USD",
                "timestamp": "2026-12-12T01:30:00-05:00",
            },
            # Naive timestamp (no tz) -> skipped from off-hours check + limitation
            {
                "transaction_id": "naive-ts",
                "merchant_id": "grocer",
                "amount": "-20.00",
                "currency": "USD",
                "timestamp": "2026-12-12T02:00:00",
            },
        ]
    )
    assert any("lacking explicit timezone" in lim for lim in norm_limits)
    signals, _ = detector.detect(
        transactions=txs, alerts=[], baseline_cutoff=cutoff, data_source="audit"
    )
    timing_txs = [s.related_tx_ids[0] for s in signals if s.indicator_type == "unusual_timing"]
    assert timing_txs == ["est-night"]


# 5. Audit Verification: ATLAS remains mock while FINN & SHERLOCK are real
async def test_audit_nexus_preserves_finn_sherlock_and_mock_atlas() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    orch = NexusOrchestrator(permission_engine=engine)
    admin_id = IdentityContext(
        user_id=uuid4(),
        role=DashboardRole.ADMIN,
        account_status="active",
        request_id="req-p5-audit",
        authorized_scope=DataScope.ADMIN_SCOPE,
    )
    status, plan, result, error = await orch.run_task(
        task_id=uuid4(),
        identity=admin_id,
        query="Analyze spending, fraud alerts, and merchant performance",
        customer_id=uuid4(),
    )
    assert error is None
    assert status == TaskStatus.COMPLETED
    assert plan is not None
    assert set(plan.selected_agents) == {AgentName.FINN, AgentName.SHERLOCK, AgentName.ATLAS}
    assert result is not None
    assert "finn" in result.metrics
    assert "sherlock" in result.metrics
    assert "atlas" in result.metrics
    assert result.contains_mock_data is True
