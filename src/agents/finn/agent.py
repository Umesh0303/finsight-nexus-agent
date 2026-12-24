"""FINN Financial Intelligence Agent implementation."""

import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from src.agents.finn.analyzers import (
    AccountAnalyzer,
    FinancialCalculator,
    TransactionNormalizer,
)
from src.agents.finn.classifier import FinancialIntentClassifier
from src.agents.finn.data_provider import (
    FinancialDataProvider,
    GatewayFinancialDataProvider,
)
from src.agents.finn.schemas import (
    AnalysisPeriod,
    FinancialFinding,
    FinnAnalysisResponse,
    TransactionDirection,
)
from src.agents.nexus.schemas import SubAgentResponse, SubAgentTaskInput
from src.api.exceptions import AuthorizationError
from src.identity.models import IdentityContext
from src.integrations.interfaces import LLMClient
from src.permissions.controller import PermissionEngine
from src.permissions.models import AgentExecutionContext
from src.schemas.tasks import AgentName


class FinnAgent:
    """Financial Intelligence Agent using deterministic Decimal calculations."""

    def __init__(
        self,
        *,
        permission_engine: PermissionEngine,
        data_provider: FinancialDataProvider | None = None,
        classifier: FinancialIntentClassifier | None = None,
        llm_client: LLMClient | None = None,
        reference_now: datetime | None = None,
    ) -> None:
        self._provider: FinancialDataProvider = data_provider or GatewayFinancialDataProvider(
            permission_engine=permission_engine
        )
        self._classifier = classifier or FinancialIntentClassifier(llm_client=llm_client)
        self._account_analyzer = AccountAnalyzer()
        self._tx_normalizer = TransactionNormalizer()
        self._calculator = FinancialCalculator()
        self._reference_now = reference_now

    @property
    def agent_name(self) -> str:
        return AgentName.FINN.value

    async def execute(
        self, task: SubAgentTaskInput, agent_ctx: AgentExecutionContext
    ) -> SubAgentResponse:
        """SubAgentAdapter entry point invoked by NEXUS ExecutionManager."""
        start = time.perf_counter()

        if agent_ctx.agent != AgentName.FINN:
            return SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="failed",
                limitations=["Invalid AgentExecutionContext: expected 'finn'."],
                is_mock=self._provider.is_mock,
            )

        if task.identity is None:
            return SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="failed",
                limitations=["Missing trusted IdentityContext for FINN data access."],
                is_mock=self._provider.is_mock,
            )

        if task.customer_id is None:
            duration_ms = round((time.perf_counter() - start) * 1000, 3)
            return SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="skipped",
                findings=[],
                evidence_references=[],
                metrics={},
                recommendations=[],
                confidence=0.0,
                limitations=[
                    "No customer_id was provided; FINN cannot retrieve customer-scoped "
                    "financial records without an authorized customer_id."
                ],
                execution_duration_ms=duration_ms,
                is_mock=self._provider.is_mock,
                invoked_tools=[],
                successful_tool_count=0,
                failed_tool_count=0,
                skip_or_block_reason="missing_customer_id",
            )

        try:
            analysis = await self.analyze(
                identity=task.identity,
                agent_ctx=agent_ctx,
                query=task.objective,
                customer_id=task.customer_id,
            )
        except AuthorizationError as exc:
            duration_ms = round((time.perf_counter() - start) * 1000, 3)
            return SubAgentResponse(
                agent_name=AgentName.FINN,
                execution_status="blocked",
                limitations=[f"{exc.error_code}: {exc.message}"],
                execution_duration_ms=duration_ms,
                is_mock=self._provider.is_mock,
                skip_or_block_reason=exc.error_code,
            )

        duration_ms = round((time.perf_counter() - start) * 1000, 3)
        metrics_map: dict[str, float | int | str] = {m.name: m.value for m in analysis.metrics}
        structured_payload = {
            "customer_id": analysis.customer_id,
            "account_summary": (
                analysis.account_summary.model_dump(mode="json")
                if analysis.account_summary is not None
                else None
            ),
            "total_balance": analysis.total_balance,
            "income_summary": analysis.income_summary,
            "expense_summary": analysis.expense_summary,
            "spending_categories": analysis.spending_categories,
            "cash_flow": analysis.cash_flow,
            "trends": analysis.trends,
            "recurring_payments": analysis.recurring_payments,
            "insights": analysis.insights,
            "recommendations": analysis.recommendations,
            "reporting_period": (
                analysis.reporting_period.model_dump(mode="json")
                if analysis.reporting_period is not None
                else None
            ),
            "data_source": analysis.data_source,
        }
        return SubAgentResponse(
            agent_name=AgentName.FINN,
            execution_status="success" if analysis.status == "success" else "failed",
            findings=[f"{f.title}: {f.summary}" for f in analysis.findings],
            evidence_references=analysis.evidence_references,
            metrics=metrics_map,
            recommendations=analysis.recommendations,
            confidence=analysis.confidence,
            limitations=analysis.limitations,
            execution_duration_ms=duration_ms,
            is_mock=analysis.is_mock,
            invoked_tools=["get_account_balances", "get_transaction_history"],
            successful_tool_count=2 if analysis.status == "success" else 0,
            failed_tool_count=0 if analysis.status == "success" else 1,
            structured_payload=structured_payload,
        )

    async def analyze(
        self,
        *,
        identity: IdentityContext,
        agent_ctx: AgentExecutionContext,
        query: str,
        customer_id: str | UUID,
        scoped_customer_ids: tuple[str | UUID, ...] | None = None,
        period_days: int = 30,
    ) -> FinnAnalysisResponse:
        """Perform full deterministic financial analysis for an authorized customer."""
        if agent_ctx.agent != AgentName.FINN:
            raise AuthorizationError(
                "Invalid agent execution context for FINN.",
                error_code="invalid_agent_context",
            )

        intent = await self._classifier.classify(query)
        now = self._reference_now or datetime.now(UTC)
        current_start = now - timedelta(days=period_days)
        previous_start = current_start - timedelta(days=period_days)
        period = AnalysisPeriod(
            start=current_start,
            end=now,
            label=f"last_{period_days}_days",
            duration_days=period_days,
        )

        raw_accounts = await self._provider.fetch_accounts(
            identity=identity,
            agent_ctx=agent_ctx,
            customer_ids=(customer_id,),
            scoped_customer_ids=scoped_customer_ids,
        )
        raw_transactions = await self._provider.fetch_transactions(
            identity=identity,
            agent_ctx=agent_ctx,
            customer_ids=(customer_id,),
            scoped_customer_ids=scoped_customer_ids,
        )

        limitations: list[str] = []
        if self._provider.is_mock:
            limitations.append(
                f"Using synthetic financial fixtures (data_source='{self._provider.data_source}')."
            )

        account_summary, acc_limits = self._account_analyzer.analyze(raw_accounts)
        limitations.extend(acc_limits)

        settled_txs, _, tx_limits = self._tx_normalizer.normalize(raw_transactions)
        limitations.extend(tx_limits)

        primary_currency, currency_txs, cur_limits = self._calculator.select_primary_currency(
            settled_txs
        )
        limitations.extend(cur_limits)

        if primary_currency is None:
            if account_summary.total_balance_by_currency:
                primary_currency = next(iter(account_summary.total_balance_by_currency.keys()))
            else:
                primary_currency = "UNKNOWN"

        current_txs = [t for t in currency_txs if current_start <= t.occurred_at <= now]
        previous_txs = [t for t in currency_txs if previous_start <= t.occurred_at < current_start]

        metrics, cat_spend, merch_spend = self._calculator.compute_kpis(
            transactions=current_txs,
            currency=primary_currency,
            period=period,
        )
        pop_metric, pop_limits = self._calculator.compute_period_comparison(
            current_txs=current_txs,
            previous_txs=previous_txs,
            currency=primary_currency,
            period_label=f"{period.label}_vs_prior_{period_days}_days",
        )
        limitations.extend(pop_limits)
        if pop_metric is not None:
            metrics.append(pop_metric)

        findings: list[FinancialFinding] = []
        evidence_refs: list[str] = []
        recommendations: list[str] = []

        if account_summary.account_count > 0:
            acc_ref = f"finn://{self._provider.data_source}/accounts/{len(raw_accounts)}"
            evidence_refs.append(acc_ref)
            if account_summary.total_balance_by_currency:
                bal_str = ", ".join(
                    f"{cur} {amt}" for cur, amt in account_summary.total_balance_by_currency.items()
                )
                findings.append(
                    FinancialFinding(
                        title="Account Balances",
                        summary=(
                            f"Analyzed {account_summary.account_count} authorized account(s); "
                            f"total balance: {bal_str}."
                        ),
                        evidence_ref=acc_ref,
                    )
                )
            else:
                status_str = ", ".join(
                    f"{k}={v}" for k, v in sorted(account_summary.statuses.items())
                )
                findings.append(
                    FinancialFinding(
                        title="Account Metadata Summary",
                        summary=(
                            f"Analyzed {account_summary.account_count} authorized account(s) "
                            f"(statuses: {status_str or 'unknown'}; balances not stored in source)."
                        ),
                        evidence_ref=acc_ref,
                    )
                )
        else:
            limitations.append("No authorized account records were available.")

        if current_txs:
            tx_ref = f"finn://{self._provider.data_source}/transactions/{len(current_txs)}"
            evidence_refs.append(tx_ref)
            metrics_by_name = {m.name: m.value for m in metrics}
            findings.append(
                FinancialFinding(
                    title="Cash Flow & Transaction Summary",
                    summary=(
                        f"{len(current_txs)} settled {primary_currency} transaction(s) in "
                        f"{period.label}: credits={metrics_by_name.get('total_credits', '0.00')}, "
                        f"debits={metrics_by_name.get('total_debits', '0.00')}, "
                        f"net_cash_flow={metrics_by_name.get('net_cash_flow', '0.00')}."
                    ),
                    evidence_ref=tx_ref,
                )
            )
            if cat_spend:
                top_cat, top_amt = next(iter(cat_spend.items()))
                findings.append(
                    FinancialFinding(
                        title="Top Spending Category",
                        summary=(
                            f"Highest spending category is '{top_cat}' at "
                            f"{primary_currency} {top_amt}."
                        ),
                        evidence_ref=tx_ref,
                    )
                )
                recommendations.append(
                    f"Monitor '{top_cat}' spending ({primary_currency} {top_amt} "
                    f"in {period.label})."
                )
        else:
            limitations.append(f"No settled transactions found in {period.label}.")

        confidence = 0.0
        if findings:
            confidence = 0.88 if not self._provider.is_mock else 0.80

        exec_meta: dict[str, Any] = {
            "scope": agent_ctx.effective_scope.value,
            "account_count": account_summary.account_count,
            "settled_tx_in_period": len(current_txs),
            "top_merchants": dict(list(merch_spend.items())[:5]),
            "categories": cat_spend,
        }

        metrics_lookup = {m.name: m.value for m in metrics}
        income_summary: dict[str, str] = (
            {"total_income": metrics_lookup["total_credits"], "currency": primary_currency}
            if "total_credits" in metrics_lookup
            else {}
        )
        expense_summary: dict[str, str] = (
            {"total_expenses": metrics_lookup["total_debits"], "currency": primary_currency}
            if "total_debits" in metrics_lookup
            else {}
        )
        cash_flow: dict[str, str] = (
            {
                "inflows": metrics_lookup["total_credits"],
                "outflows": metrics_lookup["total_debits"],
                "net_cash_flow": metrics_lookup["net_cash_flow"],
                "currency": primary_currency,
            }
            if "net_cash_flow" in metrics_lookup
            else {}
        )
        spending_categories = [
            {"category": cat, "amount": amt, "currency": primary_currency}
            for cat, amt in cat_spend.items()
        ]

        monthly_buckets: dict[str, dict[str, Decimal]] = defaultdict(
            lambda: {"inflows": Decimal("0.00"), "outflows": Decimal("0.00")}
        )
        for tx in current_txs:
            ym = tx.occurred_at.strftime("%Y-%m")
            if tx.direction == TransactionDirection.CREDIT:
                monthly_buckets[ym]["inflows"] += tx.amount
            else:
                monthly_buckets[ym]["outflows"] += tx.amount
        trends: list[dict[str, Any]] = [
            {
                "month": ym,
                "inflows": str(vals["inflows"]),
                "outflows": str(vals["outflows"]),
                "net_cash_flow": str(vals["inflows"] - vals["outflows"]),
                "currency": primary_currency,
            }
            for ym, vals in sorted(monthly_buckets.items())
        ]
        if pop_metric is not None:
            trends.append(
                {
                    "comparison_period": pop_metric.period,
                    "spend_change_pct": pop_metric.value,
                    "unit": pop_metric.unit,
                }
            )

        recurring_payments = [
            {
                "merchant_name": tx.merchant_name,
                "category": tx.category,
                "amount": str(tx.amount),
                "currency": tx.currency,
            }
            for tx in current_txs
            if tx.is_recurring and tx.direction == TransactionDirection.DEBIT
        ]

        return FinnAnalysisResponse(
            status="success",
            intent=intent,
            customer_scope=agent_ctx.effective_scope.value,
            period=period,
            currency=primary_currency,
            customer_id=str(customer_id),
            account_summary=account_summary,
            total_balance=dict(account_summary.total_balance_by_currency),
            income_summary=income_summary,
            expense_summary=expense_summary,
            spending_categories=spending_categories,
            cash_flow=cash_flow,
            trends=trends,
            recurring_payments=recurring_payments,
            insights=[f.summary for f in findings],
            reporting_period=period,
            findings=findings,
            metrics=metrics,
            evidence_references=evidence_refs,
            recommendations=recommendations,
            confidence=confidence,
            limitations=limitations,
            data_source=self._provider.data_source,
            is_mock=self._provider.is_mock,
            execution_metadata=exec_meta,
        )
