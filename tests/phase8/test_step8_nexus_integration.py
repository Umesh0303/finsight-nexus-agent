"""End-to-end tests for Phase 8 Step 8: NEXUS Workflow & API Integration."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from src.agents.nexus.orchestrator import NexusOrchestrator
from src.agents.nexus.schemas import (
    AggregatedTaskResult,
    ExecutionStrategy,
    IntentCategory,
)
from src.api.dependencies import (
    get_approval_engine,
    get_approval_repository,
    get_execution_engine,
    get_execution_repository,
    get_identity_context,
    get_task_repository,
)
from src.api.exceptions import AuthorizationError
from src.approvals.catalog import ActionType, ExecutionMode
from src.approvals.engine import HumanInTheLoopApprovalEngine
from src.approvals.repository import InMemoryApprovalRepository
from src.approvals.risk_policy_evaluator import DeterministicRiskPolicyEvaluator
from src.approvals.schemas import ApprovalStatus
from src.audit.service import AuditService, InMemoryAuditRepository
from src.config.settings import Settings
from src.execution.adapters import AllowlistedAdapterRegistry
from src.execution.engine import ControlledActionExecutionEngine, ExecutionEngineError
from src.execution.repository import InMemoryExecutionRepository
from src.execution.schemas import ExecutionStatus, VerificationStatus
from src.execution.verifier import (
    DeterministicVerificationEngine,
    InMemoryVerificationRepository,
)
from src.identity.models import DashboardRole, DataScope, IdentityContext
from src.main import create_app
from src.memory.task_store import TaskRecord
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName, TaskStatus

_NOW = datetime.now(UTC)


def _identity(
    role: DashboardRole = DashboardRole.RISK_ANALYST,
    scope: DataScope = DataScope.RISK_SCOPE,
) -> IdentityContext:
    return IdentityContext(
        user_id=uuid4(),
        role=role,
        account_status="active",
        request_id="req-step8-001",
        authorized_scope=scope,
    )


class TestStep8NexusEndToEndIntegration:
    @pytest.mark.asyncio
    async def test_full_end_to_end_pipeline_with_separate_approval_and_execution(self) -> None:
        audit_repo = InMemoryAuditRepository()
        audit_svc = AuditService(repository=audit_repo)
        perm_engine = PermissionEngine(audit_service=audit_svc)
        approval_repo = InMemoryApprovalRepository()
        execution_repo = InMemoryExecutionRepository()
        verification_repo = InMemoryVerificationRepository()
        evaluator = DeterministicRiskPolicyEvaluator(permission_engine=perm_engine)
        approval_engine = HumanInTheLoopApprovalEngine(
            repository=approval_repo,
            policy_evaluator=evaluator,
            audit_service=audit_svc,
        )
        verifier = DeterministicVerificationEngine(
            repository=verification_repo,
            audit_service=audit_svc,
        )
        exec_engine = ControlledActionExecutionEngine(
            approval_repository=approval_repo,
            execution_repository=execution_repo,
            adapter_registry=AllowlistedAdapterRegistry(),
            policy_evaluator=evaluator,
            permission_engine=perm_engine,
            audit_service=audit_svc,
            verifier=verifier,
        )
        orchestrator = NexusOrchestrator(permission_engine=perm_engine)

        requester = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        approver = _identity(DashboardRole.ADMIN, DataScope.ADMIN_SCOPE)
        task_id = uuid4()
        agg = AggregatedTaskResult(
            task_id=task_id,
            intent=IntentCategory.FRAUD_INVESTIGATION,
            selected_agents=[AgentName.SHERLOCK],
            successful_agents=[AgentName.SHERLOCK],
            execution_strategy=ExecutionStrategy.SINGLE,
            findings=[
                {
                    "source_agent": AgentName.SHERLOCK.value,
                    "finding": "High-velocity anomaly cluster detected.",
                }
            ],
            evidence_references=[
                {"source_agent": AgentName.SHERLOCK.value, "reference": "txn-801"}
            ],
            metrics={AgentName.SHERLOCK.value: {"risk_score": "76.00"}},
            data_sources={AgentName.SHERLOCK.value: "synthetic_fixture"},
            overall_confidence=0.91,
            contains_mock_data=True,
        )

        # 1. NEXUS evaluates & queues pending approval (never executes!)
        pipeline_res = await orchestrator.evaluate_and_plan_action(
            task_id=task_id,
            correlation_id="corr-step8-01",
            identity=requester,
            aggregated_result=agg,
            target_resource_id="case-801",
            proposed_parameters={
                "case_title": "Velocity anomaly cluster",
                "severity": "high",
                "suspect_transaction_ids": ["txn-801"],
            },
            approval_engine=approval_engine,
            now=_NOW,
        )
        assert pipeline_res.task_status == TaskStatus.AWAITING_APPROVAL
        assert pipeline_res.action_proposal is not None
        assert pipeline_res.approval_request is not None
        assert pipeline_res.approval_request.status == ApprovalStatus.PENDING_APPROVAL
        action_id = pipeline_res.action_proposal.action_id

        # 2. Cannot execute before approval
        with pytest.raises(ExecutionEngineError) as exc_pre:
            await exec_engine.execute_approved_action(
                action_id=action_id,
                executor_identity=requester,
                requester_identity=requester,
                now=_NOW,
            )
        assert exc_pre.value.reason_code == "approval_required"

        # 3. Separate API / Engine approval + separate execution + verification
        app = create_app(settings=Settings(_env_file=None))
        current_actor = {"identity": approver}
        app.dependency_overrides[get_identity_context] = lambda: current_actor["identity"]
        app.dependency_overrides[get_approval_repository] = lambda: approval_repo
        app.dependency_overrides[get_execution_repository] = lambda: execution_repo
        app.dependency_overrides[get_approval_engine] = lambda: approval_engine
        app.dependency_overrides[get_execution_engine] = lambda: exec_engine

        class _TaskRepo:
            async def get_task(
                self,
                candidate_id: UUID,
                *,
                actor_user_id: UUID,
                is_admin: bool = False,
                **_: object,
            ) -> TaskRecord | None:
                if candidate_id != task_id:
                    return None
                if actor_user_id != requester.user_id and not is_admin:
                    return None
                return TaskRecord(
                    task_id=task_id,
                    owner_user_id=requester.user_id,
                    owner_role=requester.role.value,
                    query="Synthetic fraud investigation",
                )

        app.dependency_overrides[get_task_repository] = lambda: _TaskRepo()

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # Approve endpoint does NOT execute
            resp_app = await client.post(
                f"/api/v1/agent/actions/{action_id}/approve",
                json={"expected_payload_hash": pipeline_res.action_proposal.payload_hash},
            )
            assert resp_app.status_code == 200
            assert resp_app.json()["status"] == ApprovalStatus.APPROVED.value
            assert await execution_repo.get_by_action_id(action_id) is None

            # Separate execute endpoint executes + verifies
            current_actor["identity"] = requester
            resp_exec = await client.post(f"/api/v1/agent/actions/{action_id}/execute")
            assert resp_exec.status_code == 200
            body = resp_exec.json()
            assert body["status"] == ExecutionStatus.COMPLETED.value
            assert body["verification_status"] == VerificationStatus.VERIFIED.value
            assert body["is_mock"] is True
            assert body["execution_mode"] == ExecutionMode.MOCK_ADAPTER.value
            assert body["action_type"] == ActionType.CREATE_FRAUD_CASE.value
            exec_record = await execution_repo.get_by_action_id(action_id)
            assert exec_record is not None
            saved_verif = await verification_repo.get_by_execution_id(exec_record.execution_id)
            assert saved_verif is not None
            assert saved_verif.result.verification_status == VerificationStatus.VERIFIED

            # List actions for task
            resp_list = await client.get(f"/api/v1/agent/tasks/{task_id}/actions")
            assert resp_list.status_code == 200
            assert len(resp_list.json()) == 1
            assert resp_list.json()[0]["execution"]["status"] == ExecutionStatus.COMPLETED.value

            # A different same-scope user cannot list the requester's actions.
            current_actor["identity"] = _identity(
                DashboardRole.RISK_ANALYST,
                DataScope.RISK_SCOPE,
            )
            resp_peer = await client.get(f"/api/v1/agent/tasks/{task_id}/actions")
            assert resp_peer.status_code == 404

            # Customer role denied
            current_actor["identity"] = _identity(DashboardRole.CUSTOMER, DataScope.NONE)
            resp_cust = await client.get(f"/api/v1/agent/tasks/{task_id}/actions")
            assert resp_cust.status_code == 403

    @pytest.mark.asyncio
    async def test_nexus_enforces_policy_and_fails_closed_without_approval_engine(self) -> None:
        audit_repo = InMemoryAuditRepository()
        audit_svc = AuditService(repository=audit_repo)
        perm_engine = PermissionEngine(audit_service=audit_svc)
        orchestrator = NexusOrchestrator(permission_engine=perm_engine)
        requester = _identity(DashboardRole.RISK_ANALYST, DataScope.RISK_SCOPE)
        task_id = uuid4()
        agg = AggregatedTaskResult(
            task_id=task_id,
            intent=IntentCategory.FRAUD_INVESTIGATION,
            selected_agents=[AgentName.SHERLOCK],
            successful_agents=[AgentName.SHERLOCK],
            execution_strategy=ExecutionStrategy.SINGLE,
            findings=[
                {
                    "source_agent": AgentName.SHERLOCK.value,
                    "finding": "High-velocity anomaly cluster detected.",
                }
            ],
            evidence_references=[
                {"source_agent": AgentName.SHERLOCK.value, "reference": "txn-901"}
            ],
            metrics={AgentName.SHERLOCK.value: {"risk_score": "76.00"}},
            data_sources={AgentName.SHERLOCK.value: "synthetic_fixture"},
            overall_confidence=0.91,
            contains_mock_data=True,
        )

        # 1. approval_engine=None still evaluates policy and fails closed
        res_no_engine = await orchestrator.evaluate_and_plan_action(
            task_id=task_id,
            correlation_id="corr-step8-high01",
            identity=requester,
            aggregated_result=agg,
            target_resource_id="case-901",
            proposed_parameters={
                "case_title": "Velocity anomaly cluster",
                "severity": "high",
                "suspect_transaction_ids": ["txn-901"],
            },
            approval_engine=None,
            now=_NOW,
        )
        assert res_no_engine.task_status == TaskStatus.FAILED
        assert res_no_engine.action_proposal is None
        assert res_no_engine.approval_request is None
        assert res_no_engine.error is not None
        assert res_no_engine.error.startswith("approval_engine_unavailable:")

        # 2. Policy denial (customer role) fails closed before approval creation
        approval_repo = InMemoryApprovalRepository()
        evaluator = DeterministicRiskPolicyEvaluator(permission_engine=perm_engine)
        approval_engine = HumanInTheLoopApprovalEngine(
            repository=approval_repo, policy_evaluator=evaluator, audit_service=audit_svc
        )
        customer = _identity(DashboardRole.CUSTOMER, DataScope.NONE)
        res_denied = await orchestrator.evaluate_and_plan_action(
            task_id=task_id,
            correlation_id="corr-step8-high01-cust",
            identity=customer,
            aggregated_result=agg,
            target_resource_id="case-902",
            proposed_parameters={
                "case_title": "Velocity anomaly cluster",
                "severity": "high",
                "suspect_transaction_ids": ["txn-901"],
            },
            approval_engine=approval_engine,
            now=_NOW,
        )
        assert res_denied.task_status == TaskStatus.REJECTED
        assert res_denied.action_proposal is None
        assert res_denied.approval_request is None
        assert len(await approval_repo.list_by_task_id(task_id)) == 0

        # 3. Invalid proposal parameters fail closed
        res_invalid = await orchestrator.evaluate_and_plan_action(
            task_id=task_id,
            correlation_id="corr-step8-high01-invalid",
            identity=requester,
            aggregated_result=agg,
            target_resource_id="case-903",
            proposed_parameters={
                "case_title": "Velocity anomaly cluster",
                "severity": "high",
                "suspect_transaction_ids": ["txn-901"],
                "unexpected_field": "injected",
            },
            approval_engine=approval_engine,
            now=_NOW,
        )
        assert res_invalid.task_status == TaskStatus.FAILED
        assert res_invalid.approval_request is None

        # 4. PermissionEngine denial fails closed
        class _DenyPermEngine(PermissionEngine):
            async def authorize_agent(
                self,
                *,
                identity: IdentityContext,
                agent: AgentName,
                issued_by: Any = "api_gateway",
            ) -> Any:
                raise AuthorizationError(
                    "revoked",
                    error_code="agent_permission_revoked",
                )

        denying_orch = NexusOrchestrator(
            permission_engine=_DenyPermEngine(audit_service=audit_svc)
        )
        res_perm = await denying_orch.evaluate_and_plan_action(
            task_id=task_id,
            correlation_id="corr-step8-high01-perm",
            identity=requester,
            aggregated_result=agg,
            target_resource_id="case-904",
            proposed_parameters={
                "case_title": "Velocity anomaly cluster",
                "severity": "high",
                "suspect_transaction_ids": ["txn-901"],
            },
            approval_engine=approval_engine,
            now=_NOW,
        )
        assert res_perm.task_status == TaskStatus.REJECTED
        assert res_perm.action_proposal is None
        assert res_perm.approval_request is None
        assert res_perm.error is not None

        # 5. Unexpected evaluator error fails closed without creating approval
        class _BoomPermEngine(PermissionEngine):
            async def authorize_agent(
                self,
                *,
                identity: IdentityContext,
                agent: AgentName,
                issued_by: Any = "api_gateway",
            ) -> Any:
                raise RuntimeError("unexpected policy backend crash")

        boom_orch = NexusOrchestrator(
            permission_engine=_BoomPermEngine(audit_service=audit_svc)
        )
        with pytest.raises(RuntimeError, match="unexpected policy backend crash"):
            await boom_orch.evaluate_and_plan_action(
                task_id=task_id,
                correlation_id="corr-step8-high01-boom",
                identity=requester,
                aggregated_result=agg,
                target_resource_id="case-905",
                proposed_parameters={
                    "case_title": "Velocity anomaly cluster",
                    "severity": "high",
                    "suspect_transaction_ids": ["txn-901"],
                },
                approval_engine=approval_engine,
                now=_NOW,
            )
        assert len(await approval_repo.list_by_task_id(task_id)) == 0
