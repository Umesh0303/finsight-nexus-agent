"""PostgreSQL repositories for Phase 19 ATLAS dashboards and SHERLOCK fraud cases."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from psycopg import sql
from psycopg.types.json import Jsonb

from src.agents.atlas.schemas import AtlasDashboardContract
from src.data_access.db import PostgresDatabase
from src.fraud_cases.schemas import (
    CaseReviewDecision,
    CaseStatus,
    CustomerVerificationRecord,
    CustomerVerificationStatus,
    FraudCaseAuditEntry,
    FraudCaseReviewRecord,
    FraudInvestigationCase,
)


def _q(schema: str, query: str) -> sql.Composed:
    """Safely format a parameterized SQL template with a validated schema Identifier."""
    return sql.SQL(query).format(schema=sql.Identifier(schema))


class PostgresDashboardRepository:
    """PostgreSQL repository for generated ATLAS interactive dashboards."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    async def save(
        self,
        dashboard: AtlasDashboardContract,
        *,
        generated_by: UUID | None = None,
        generated_by_role: str = "admin",
    ) -> None:
        """Persist a generated dashboard contract into agent_dashboard_results."""
        actor_uuid = generated_by or UUID("00000000-0000-0000-0000-000000000000")
        async with self._db.unit_of_work(
            actor_user_id=actor_uuid,
            actor_role=generated_by_role,
        ) as uow:
            await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    INSERT INTO {schema}.agent_dashboard_results (
                        dashboard_id, generated_by, generated_by_role,
                        title, data_source, dashboard_payload, generated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (dashboard_id) DO UPDATE SET
                        dashboard_payload = EXCLUDED.dashboard_payload,
                        generated_at = EXCLUDED.generated_at
                    """,
                ),
                (
                    dashboard.dashboard_id,
                    actor_uuid,
                    generated_by_role,
                    dashboard.title,
                    dashboard.data_source,
                    Jsonb(dashboard.model_dump(mode="json")),
                    dashboard.generated_at,
                ),
            )

    async def get(self, dashboard_id: str) -> AtlasDashboardContract | None:
        """Retrieve a persisted ATLAS dashboard contract by dashboard_id."""
        async with self._db.unit_of_work(actor_role="admin") as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT dashboard_payload
                    FROM {schema}.agent_dashboard_results
                    WHERE dashboard_id = %s
                    """,
                ),
                (dashboard_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return AtlasDashboardContract.model_validate(row["dashboard_payload"])


class PostgresFraudCaseRepository:
    """PostgreSQL repository for SHERLOCK fraud cases, verifications, and reviews."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def next_case_id(self) -> str:
        """Generate a unique case ID."""
        return f"CASE-{uuid4().hex[:8].upper()}"

    async def save(self, case: FraudInvestigationCase) -> None:
        """Persist or update a fraud investigation case and its child records."""
        async with self._db.unit_of_work(actor_role="admin") as uow:
            await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    INSERT INTO {schema}.fraud_investigation_cases (
                        case_id, customer_id, transaction_id, alert_id, investigation_id,
                        status, risk_level, risk_score, sherlock_summary,
                        suspicious_indicators, customer_verification_status,
                        data_source, created_by, created_at, updated_at, reviewed_at,
                        audit_history
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (case_id) DO UPDATE SET
                        status = EXCLUDED.status,
                        customer_verification_status = EXCLUDED.customer_verification_status,
                        updated_at = EXCLUDED.updated_at,
                        reviewed_at = EXCLUDED.reviewed_at,
                        audit_history = EXCLUDED.audit_history
                    """,
                ),
                (
                    case.case_id,
                    case.customer_id,
                    case.transaction_id,
                    case.alert_id,
                    case.investigation_id,
                    case.status.value,
                    case.risk_level,
                    case.risk_score,
                    case.sherlock_summary,
                    Jsonb(case.suspicious_indicators),
                    case.customer_verification_status.value,
                    case.data_source,
                    case.created_by,
                    case.created_at,
                    case.updated_at,
                    case.reviewed_at,
                    Jsonb([a.model_dump(mode="json") for a in case.audit_history]),
                ),
            )

            for idx, ref in enumerate(case.evidence_references):
                ev_id = f"{case.case_id}-ev-{idx}"
                await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        INSERT INTO {schema}.fraud_case_evidence (
                            evidence_id, case_id, evidence_ref, indicator_payload
                        )
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (evidence_id) DO NOTHING
                        """,
                    ),
                    (ev_id, case.case_id, ref, Jsonb({})),
                )

            for ver in case.verification_records:
                await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        INSERT INTO {schema}.customer_verification_records (
                            verification_id, case_id, customer_id, status,
                            outcome_notes, recorded_by, recorded_by_role, recorded_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (verification_id) DO NOTHING
                        """,
                    ),
                    (
                        ver.verification_id,
                        ver.case_id,
                        ver.customer_id,
                        ver.status.value,
                        ver.outcome_notes,
                        ver.recorded_by,
                        ver.recorded_by_role,
                        ver.recorded_at,
                    ),
                )

            for rev in case.reviews:
                await uow.conn.execute(
                    _q(
                        self._db.schema,
                        """
                        INSERT INTO {schema}.fraud_case_reviews (
                            review_id, case_id, reviewer_id, reviewer_role,
                            decision, decision_reason, evidence_references,
                            idempotency_key, reviewed_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (review_id) DO NOTHING
                        """,
                    ),
                    (
                        rev.review_id,
                        rev.case_id,
                        rev.reviewer_id,
                        rev.reviewer_role,
                        rev.decision.value,
                        rev.decision_reason,
                        Jsonb(rev.evidence_references),
                        rev.idempotency_key,
                        rev.reviewed_at,
                    ),
                )

    async def _hydrate_case(
        self, conn: Any, row: dict[str, Any]
    ) -> FraudInvestigationCase:
        case_id = str(row["case_id"])
        cur = await conn.execute(
            _q(
                self._db.schema,
                """
                SELECT evidence_ref FROM {schema}.fraud_case_evidence
                WHERE case_id = %s ORDER BY evidence_id ASC
                """,
            ),
            (case_id,),
        )
        ev_rows = await cur.fetchall()
        evidence_refs = [str(r["evidence_ref"]) for r in ev_rows]

        cur = await conn.execute(
            _q(
                self._db.schema,
                """
                SELECT * FROM {schema}.customer_verification_records
                WHERE case_id = %s ORDER BY recorded_at ASC
                """,
            ),
            (case_id,),
        )
        ver_rows = await cur.fetchall()
        verifications = [
            CustomerVerificationRecord(
                verification_id=str(v["verification_id"]),
                case_id=str(v["case_id"]),
                customer_id=str(v["customer_id"]),
                status=CustomerVerificationStatus(str(v["status"])),
                outcome_notes=str(v["outcome_notes"]),
                recorded_by=v["recorded_by"],
                recorded_by_role=str(v["recorded_by_role"]),
                recorded_at=v["recorded_at"],
            )
            for v in ver_rows
        ]

        cur = await conn.execute(
            _q(
                self._db.schema,
                """
                SELECT * FROM {schema}.fraud_case_reviews
                WHERE case_id = %s ORDER BY reviewed_at ASC
                """,
            ),
            (case_id,),
        )
        rev_rows = await cur.fetchall()
        reviews = [
            FraudCaseReviewRecord(
                review_id=str(r["review_id"]),
                case_id=str(r["case_id"]),
                reviewer_id=r["reviewer_id"],
                reviewer_role=str(r["reviewer_role"]),
                decision=CaseReviewDecision(str(r["decision"])),
                decision_reason=str(r["decision_reason"]),
                evidence_references=list(r.get("evidence_references") or []),
                idempotency_key=r.get("idempotency_key"),
                reviewed_at=r["reviewed_at"],
            )
            for r in rev_rows
        ]

        audit_history = [
            FraudCaseAuditEntry.model_validate(a)
            for a in (row.get("audit_history") or [])
        ]

        return FraudInvestigationCase(
            case_id=case_id,
            customer_id=str(row["customer_id"]),
            transaction_id=row.get("transaction_id"),
            alert_id=row.get("alert_id"),
            investigation_id=row.get("investigation_id"),
            status=CaseStatus(str(row["status"])),
            risk_level=str(row["risk_level"]),
            risk_score=str(row["risk_score"]),
            sherlock_summary=str(row["sherlock_summary"]),
            suspicious_indicators=list(row.get("suspicious_indicators") or []),
            evidence_references=evidence_refs,
            customer_verification_status=CustomerVerificationStatus(
                str(row["customer_verification_status"])
            ),
            data_source=str(row["data_source"]),
            created_by=row["created_by"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            reviewed_at=row.get("reviewed_at"),
            verification_records=verifications,
            reviews=reviews,
            audit_history=audit_history,
        )

    async def get(self, case_id: str) -> FraudInvestigationCase | None:
        """Retrieve a fraud investigation case by case_id."""
        async with self._db.unit_of_work(actor_role="admin") as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    "SELECT * FROM {schema}.fraud_investigation_cases WHERE case_id = %s",
                ),
                (case_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            return await self._hydrate_case(uow.conn, row)

    async def list_cases(
        self,
        *,
        customer_id: str | None = None,
        status: CaseStatus | None = None,
        limit: int = 50,
    ) -> list[FraudInvestigationCase]:
        """List fraud investigation cases filtered optionally by customer_id and status."""
        status_val = status.value if status is not None else None
        async with self._db.unit_of_work(actor_role="admin") as uow:
            cur = await uow.conn.execute(
                _q(
                    self._db.schema,
                    """
                    SELECT * FROM {schema}.fraud_investigation_cases
                    WHERE (%s::text IS NULL OR customer_id = %s)
                      AND (%s::text IS NULL OR status = %s)
                    ORDER BY updated_at DESC
                    LIMIT %s
                    """,
                ),
                (customer_id, customer_id, status_val, status_val, limit),
            )
            rows = await cur.fetchall()
            return [await self._hydrate_case(uow.conn, r) for r in rows]
