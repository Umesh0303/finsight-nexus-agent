"""Phase 11 RBAC regression tests for task & approval authorization after role/scope changes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from src.agents.nexus.schemas import AggregatedTaskResult, ExecutionStrategy, IntentCategory
from src.api.dependencies import get_identity_service
from src.api.exceptions import AuthorizationError
from src.approvals.catalog import ActionType, ResourceType, RiskTier
from src.approvals.engine import ApprovalEngineError, HumanInTheLoopApprovalEngine
from src.approvals.repository import InMemoryApprovalRepository
from src.approvals.risk_policy_evaluator import DeterministicRiskPolicyEvaluator
from src.approvals.schemas import ApprovalDecision, ApprovalStatus, compute_canonical_payload_hash
from src.audit.service import AuditService
from src.config.settings import Settings
from src.data_access.postgres_repos import PostgresTaskRepository
from src.execution.schemas import ActionProposal
from src.identity.models import ROLE_TO_SCOPE, DashboardRole, DataScope, IdentityContext
from src.identity.resolver import IdentityService
from src.main import create_app
from src.memory.task_store import InMemoryTaskRepository
from src.permissions.controller import PermissionEngine
from src.schemas.tasks import AgentName, TaskStatus


def _identity(
    *,
    user_id: UUID,
    role: DashboardRole,
    scope: DataScope | None = None,
    account_status: str = "active",
) -> IdentityContext:
    return IdentityContext(
        user_id=user_id,
        role=role,
        account_status=account_status,
        request_id=f"req-{uuid4()}",
        authorized_scope=scope if scope is not None else ROLE_TO_SCOPE[role],
    )


class _MutableIdentityService(IdentityService):
    """Test double whose server-side resolved identity can change between requests."""

    def __init__(self, current_identity: IdentityContext) -> None:
        self.current_identity = current_identity

    async def resolve_identity(self, *, token: str, request_id: str) -> IdentityContext:
        return self.current_identity.model_copy(update={"request_id": request_id})


def _make_proposal(
    *,
    requester_user_id: UUID,
    task_id: UUID,
    action_type: ActionType = ActionType.CREATE_FRAUD_CASE,
    source_agent: AgentName = AgentName.SHERLOCK,
    scope: DataScope = DataScope.RISK_SCOPE,
    resource_type: ResourceType = ResourceType.FRAUD_CASE,
) -> ActionProposal:
    now = datetime.now(UTC)
    target_id = str(uuid4())
    params = {
        "case_title": "Velocity anomaly cluster",
        "severity": "high",
        "suspect_transaction_ids": ["txn-1"],
    }
    return ActionProposal(
        action_id=uuid4(),
        task_id=task_id,
        correlation_id=f"corr-{uuid4()}",
        action_type=action_type,
        risk_tier=RiskTier.TIER_2_SENSITIVE,
        description="Synthetic fraud case creation for RBAC regression test",
        business_justification="Suspicious velocity threshold exceeded in synthetic test",
        source_agent=source_agent,
        supporting_evidence=["ev-1"],
        target_resource_type=resource_type,
        target_resource_id=target_id,
        permitted_scope=scope,
        proposed_parameters=params,
        requester_user_id=requester_user_id,
        requester_role=(
            DashboardRole.ADMIN
            if scope == DataScope.ADMIN_SCOPE
            else DashboardRole.RISK_ANALYST
        ),
        idempotency_key=f"idem-{uuid4()}",
        payload_hash=compute_canonical_payload_hash(
            action_type=action_type,
            target_resource_type=resource_type.value,
            target_resource_id=target_id,
            permitted_scope=scope,
            payload=params,
        ),
        expected_outcome="Fraud case opened in review queue",
        potential_impact="Low impact triage record",
        verification_criteria=["case_id_exists"],
        created_at=now,
        expires_at=now + timedelta(hours=2),
    )


# ---------------------------------------------------------------------------
# Vulnerability A: Task access after role or scope changes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_memory_task_repo_denies_owner_after_role_or_scope_change() -> None:
    repo = InMemoryTaskRepository()
    user_id = uuid4()
    other_user_id = uuid4()

    task, _ = await repo.create_task(
        owner_user_id=user_id,
        owner_role=DashboardRole.RISK_ANALYST.value,
        query="Analyze fraud patterns for customer",
        customer_id=uuid4(),
    )
    # Attach selected agents including SHERLOCK (forbidden for business_analyst)
    task = await repo.update_task(
        task.task_id,
        actor_user_id=user_id,
        actor_role=DashboardRole.RISK_ANALYST,
        actor_scope=DataScope.RISK_SCOPE,
        status=TaskStatus.COMPLETED,
        result=AggregatedTaskResult(
            task_id=task.task_id,
            status=TaskStatus.COMPLETED,
            intent=IntentCategory.FRAUD_INVESTIGATION,
            execution_strategy=ExecutionStrategy.SEQUENTIAL,
            selected_agents=[AgentName.SHERLOCK, AgentName.FINN],
            summary="Synthetic fraud summary",
            agent_outputs={},
            limitations=[],
        ),
    )
    assert task is not None

    # Same role & scope -> allowed
    assert (
        await repo.get_task(
            task.task_id,
            actor_user_id=user_id,
            actor_role=DashboardRole.RISK_ANALYST,
            actor_scope=DataScope.RISK_SCOPE,
        )
        is not None
    )

    # Role changed from risk_analyst -> business_analyst (different scope & cannot access SHERLOCK)
    assert (
        await repo.get_task(
            task.task_id,
            actor_user_id=user_id,
            actor_role=DashboardRole.BUSINESS_ANALYST,
            actor_scope=DataScope.BUSINESS_SCOPE,
        )
        is None
    )
    assert (
        await repo.update_task(
            task.task_id,
            actor_user_id=user_id,
            actor_role=DashboardRole.BUSINESS_ANALYST,
            actor_scope=DataScope.BUSINESS_SCOPE,
            status=TaskStatus.CANCELLED,
        )
        is None
    )

    # Role downgraded to customer / unassigned -> denied
    for downgraded in (DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED):
        assert (
            await repo.get_task(
                task.task_id,
                actor_user_id=user_id,
                actor_role=downgraded,
                actor_scope=DataScope.NONE,
            )
            is None
        )

    # Cross-user denied even with same role
    assert (
        await repo.get_task(
            task.task_id,
            actor_user_id=other_user_id,
            actor_role=DashboardRole.RISK_ANALYST,
            actor_scope=DataScope.RISK_SCOPE,
        )
        is None
    )

    # Current admin retains access
    assert (
        await repo.get_task(
            task.task_id,
            actor_user_id=other_user_id,
            is_admin=True,
            actor_role=DashboardRole.ADMIN,
            actor_scope=DataScope.ADMIN_SCOPE,
        )
        is not None
    )


@pytest.mark.asyncio
async def test_postgres_task_repo_enforces_role_and_scope_consistently() -> None:
    user_id = uuid4()
    task_id = uuid4()
    now = datetime.now(UTC)
    stored_row: dict[str, Any] = {
        "task_id": task_id,
        "owner_user_id": user_id,
        "owner_role": DashboardRole.ADMIN.value,
        "query": "Admin portfolio query",
        "customer_id": None,
        "idempotency_key": None,
        "payload_fingerprint": "abc",
        "status": TaskStatus.COMPLETED.value,
        "selected_agents": [AgentName.ATLAS.value, AgentName.SHERLOCK.value],
        "plan_json": None,
        "result_json": None,
        "error": None,
        "created_at": now,
        "updated_at": now,
    }

    class _FakeCursor:
        def __init__(self, row: dict[str, Any] | None) -> None:
            self._row = row

        async def fetchone(self) -> dict[str, Any] | None:
            return self._row

    class _FakeConn:
        async def execute(self, query: Any, params: tuple[Any, ...]) -> _FakeCursor:
            # Simulate SQL WHERE filtering on owner_user_id, is_admin, and owner_role
            owner_ok = stored_row["owner_user_id"] == params[1] or bool(params[2])
            role_ok = params[3] is None or stored_row["owner_role"] == params[3]
            if not (owner_ok and role_ok):
                return _FakeCursor(None)
            return _FakeCursor(stored_row)

    class _FakeUOW:
        def __init__(self) -> None:
            self.conn = _FakeConn()

        async def __aenter__(self) -> _FakeUOW:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

    class _FakeDB:
        schema = "agent_system"

        def unit_of_work(self) -> _FakeUOW:
            return _FakeUOW()

    pg_repo = PostgresTaskRepository(_FakeDB())  # type: ignore[arg-type]

    # Downgraded from admin -> risk_analyst must be denied
    assert (
        await pg_repo.get_task(
            task_id,
            actor_user_id=user_id,
            actor_role=DashboardRole.RISK_ANALYST,
            actor_scope=DataScope.RISK_SCOPE,
        )
        is None
    )
    # Active admin retains access
    assert (
        await pg_repo.get_task(
            task_id,
            actor_user_id=user_id,
            is_admin=True,
            actor_role=DashboardRole.ADMIN,
            actor_scope=DataScope.ADMIN_SCOPE,
        )
        is not None
    )


def test_task_api_denies_status_result_actions_and_cancel_after_role_change() -> None:
    app = create_app(Settings(_env_file=None, persistence_backend="memory"))
    user_id = uuid4()
    mutable_auth = _MutableIdentityService(
        _identity(user_id=user_id, role=DashboardRole.ADMIN)
    )
    app.dependency_overrides[get_identity_service] = lambda: mutable_auth

    with TestClient(app) as client:
        headers = {"Authorization": "Bearer synthetic-valid-token"}
        create_resp = client.post(
            "/api/v1/agent/tasks",
            headers=headers,
            json={"query": "Investigate fraud alert"},
        )
        assert create_resp.status_code == 202
        task_id = create_resp.json()["request_id"]

        # While still admin, status is accessible
        ok_resp = client.get(f"/api/v1/agent/tasks/{task_id}", headers=headers)
        assert ok_resp.status_code == 200

        # Role changes to business_analyst (scope changes from admin_scope -> business_scope)
        mutable_auth.current_identity = _identity(
            user_id=user_id, role=DashboardRole.BUSINESS_ANALYST
        )

        assert client.get(f"/api/v1/agent/tasks/{task_id}", headers=headers).status_code == 404
        assert (
            client.get(f"/api/v1/agent/tasks/{task_id}/result", headers=headers).status_code
            in {404, 409}
            and client.get(f"/api/v1/agent/tasks/{task_id}/result", headers=headers).status_code
            == 404
        )
        assert (
            client.get(f"/api/v1/agent/tasks/{task_id}/actions", headers=headers).status_code
            == 404
        )
        assert (
            client.post(f"/api/v1/agent/tasks/{task_id}/cancel", headers=headers).status_code
            == 404
        )

        # Role downgraded to customer -> denied
        mutable_auth.current_identity = _identity(user_id=user_id, role=DashboardRole.CUSTOMER)
        assert client.get(f"/api/v1/agent/tasks/{task_id}", headers=headers).status_code == 403
        assert (
            client.get(f"/api/v1/agent/tasks/{task_id}/actions", headers=headers).status_code
            == 403
        )


# ---------------------------------------------------------------------------
# Vulnerability B: Approval access after role or scope changes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approval_engine_denies_historical_requester_and_approver_after_role_change() -> None:
    repo = InMemoryApprovalRepository()
    audit = AuditService()
    engine = HumanInTheLoopApprovalEngine(
        repository=repo,
        policy_evaluator=DeterministicRiskPolicyEvaluator(),
        audit_service=audit,
    )

    requester_id = uuid4()
    approver_id = uuid4()
    task_id = uuid4()

    requester_admin = _identity(user_id=requester_id, role=DashboardRole.ADMIN)
    proposal = _make_proposal(
        requester_user_id=requester_id,
        task_id=task_id,
        action_type=ActionType.CREATE_FRAUD_CASE,
        source_agent=AgentName.SHERLOCK,
        scope=DataScope.ADMIN_SCOPE,
        resource_type=ResourceType.FRAUD_CASE,
    )
    created = await engine.create_approval_request(proposal=proposal, identity=requester_admin)
    assert created.status == ApprovalStatus.PENDING_APPROVAL

    # 1. Requester role changes from admin -> business_analyst
    requester_business = _identity(user_id=requester_id, role=DashboardRole.BUSINESS_ANALYST)
    with pytest.raises(ApprovalEngineError) as exc_info:
        await engine.get_approval(action_id=proposal.action_id, caller_identity=requester_business)
    assert exc_info.value.status_code == 403

    assert (
        await engine.list_approvals_for_task(task_id=task_id, caller_identity=requester_business)
        == []
    )

    with pytest.raises(ApprovalEngineError) as cancel_exc:
        await engine.cancel_approval_request(
            action_id=proposal.action_id, actor_identity=requester_business
        )
    assert cancel_exc.value.status_code == 403

    # 2. Eligible admin approver approves the request
    approver_admin = _identity(user_id=approver_id, role=DashboardRole.ADMIN)
    approved = await engine.submit_decision(
        decision=ApprovalDecision(
            action_id=proposal.action_id,
            decision=ApprovalStatus.APPROVED,
            approver_user_id=approver_id,
            expected_payload_hash=created.payload_hash,
            decided_at=datetime.now(UTC),
            correlation_id=created.correlation_id,
        ),
        approver_identity=approver_admin,
    )
    assert approved.status == ApprovalStatus.APPROVED

    # Approver still in admin retains access
    _, fetched = await engine.get_approval(
        action_id=proposal.action_id, caller_identity=approver_admin
    )
    assert fetched.approval_id == created.approval_id

    # 3. Approver role changes to business_analyst -> historical approver_user_id denied
    approver_business = _identity(user_id=approver_id, role=DashboardRole.BUSINESS_ANALYST)
    with pytest.raises(ApprovalEngineError) as exc_approver:
        await engine.get_approval(
            action_id=proposal.action_id, caller_identity=approver_business
        )
    assert exc_approver.value.status_code == 403

    assert (
        await engine.list_approvals_for_task(task_id=task_id, caller_identity=approver_business)
        == []
    )

    # 4. Another admin retains access
    admin_id = _identity(user_id=uuid4(), role=DashboardRole.ADMIN)
    _, admin_fetched = await engine.get_approval(
        action_id=proposal.action_id, caller_identity=admin_id
    )
    assert admin_fetched.approval_id == created.approval_id


# ---------------------------------------------------------------------------
# General RBAC Matrix Verification
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_role_agent_permission_matrix_enforced() -> None:
    engine = PermissionEngine(audit_service=AuditService())
    uid = uuid4()

    # Admin: all 4 allowed
    admin = _identity(user_id=uid, role=DashboardRole.ADMIN)
    for agent in AgentName:
        ctx = await engine.authorize_agent(identity=admin, agent=agent)
        assert ctx.effective_scope == DataScope.ADMIN_SCOPE

    # Risk Analyst: NEXUS and SHERLOCK allowed; FINN and ATLAS denied
    risk = _identity(user_id=uid, role=DashboardRole.RISK_ANALYST)
    for allowed_agent in (AgentName.NEXUS, AgentName.SHERLOCK):
        ctx = await engine.authorize_agent(identity=risk, agent=allowed_agent)
        assert ctx.effective_scope == DataScope.RISK_SCOPE
    for denied_agent in (AgentName.FINN, AgentName.ATLAS):
        with pytest.raises(AuthorizationError):
            await engine.authorize_agent(identity=risk, agent=denied_agent)

    # Business Analyst: NEXUS and ATLAS allowed; FINN and SHERLOCK denied
    biz = _identity(user_id=uid, role=DashboardRole.BUSINESS_ANALYST)
    for agent in (AgentName.NEXUS, AgentName.ATLAS):
        ctx = await engine.authorize_agent(identity=biz, agent=agent)
        assert ctx.effective_scope == DataScope.BUSINESS_SCOPE
    for denied_agent in (AgentName.FINN, AgentName.SHERLOCK):
        with pytest.raises(AuthorizationError):
            await engine.authorize_agent(identity=biz, agent=denied_agent)

    # Customer & Unassigned: all denied
    for denied_role in (DashboardRole.CUSTOMER, DashboardRole.UNASSIGNED):
        ident = _identity(user_id=uid, role=denied_role)
        for agent in AgentName:
            with pytest.raises(AuthorizationError):
                await engine.authorize_agent(identity=ident, agent=agent)


@pytest.mark.asyncio
async def test_background_execution_revalidates_and_rejects_after_role_change() -> None:
    from src.agents.nexus.orchestrator import NexusOrchestrator
    from src.api.v1.tasks import _execute_task_in_background

    user_id = uuid4()
    initial_identity = _identity(user_id=user_id, role=DashboardRole.RISK_ANALYST)
    changed_identity = _identity(user_id=user_id, role=DashboardRole.BUSINESS_ANALYST)
    mutable_auth = _MutableIdentityService(changed_identity)
    task_repo = InMemoryTaskRepository()
    audit = AuditService()
    orchestrator = NexusOrchestrator(permission_engine=PermissionEngine(audit_service=audit))

    task, _ = await task_repo.create_task(
        owner_user_id=user_id,
        owner_role=initial_identity.role.value,
        query="Investigate fraud alerts",
    )
    active_tasks: dict[UUID, object] = {}
    await _execute_task_in_background(
        task_id=task.task_id,
        identity=initial_identity,
        query=task.query,
        customer_id=None,
        token="synthetic-token",
        identity_service=mutable_auth,
        orchestrator=orchestrator,
        task_repo=task_repo,
        audit_service=audit,
        active_tasks=active_tasks,  # type: ignore[arg-type]
    )

    rejected = await task_repo.get_task(
        task.task_id,
        actor_user_id=user_id,
        actor_role=DashboardRole.RISK_ANALYST,
        actor_scope=DataScope.RISK_SCOPE,
    )
    assert rejected is not None
    assert rejected.status == TaskStatus.REJECTED
    assert rejected.result is None


def test_client_role_escalation_and_idempotency_across_role_change_rejected() -> None:
    app = create_app(Settings(_env_file=None, persistence_backend="memory"))
    user_id = uuid4()
    mutable_auth = _MutableIdentityService(
        _identity(user_id=user_id, role=DashboardRole.BUSINESS_ANALYST)
    )
    app.dependency_overrides[get_identity_service] = lambda: mutable_auth

    with TestClient(app) as client:
        headers = {"Authorization": "Bearer synthetic-valid-token"}

        # Client-supplied role escalation in request body must be rejected (extra="forbid")
        esc_resp = client.post(
            "/api/v1/agent/tasks",
            headers=headers,
            json={"query": "Run atlas report", "role": "admin"},
        )
        assert esc_resp.status_code == 422

        # Create task with idempotency key under business_analyst
        resp1 = client.post(
            "/api/v1/agent/tasks",
            headers=headers,
            json={"query": "Analyze merchant trends", "idempotency_key": "idem-role-change-test"},
        )
        assert resp1.status_code == 202

        # Role changes -> replaying same idempotency key must fail with 409 conflict
        mutable_auth.current_identity = _identity(
            user_id=user_id, role=DashboardRole.ADMIN
        )
        resp2 = client.post(
            "/api/v1/agent/tasks",
            headers=headers,
            json={"query": "Analyze merchant trends", "idempotency_key": "idem-role-change-test"},
        )
        assert resp2.status_code == 409


@pytest.mark.asyncio
async def test_suspended_account_and_scope_mismatch_fail_closed_on_approvals() -> None:
    repo = InMemoryApprovalRepository()
    audit = AuditService()
    engine = HumanInTheLoopApprovalEngine(
        repository=repo,
        policy_evaluator=DeterministicRiskPolicyEvaluator(),
        audit_service=audit,
    )
    requester_id = uuid4()
    task_id = uuid4()
    requester = _identity(user_id=requester_id, role=DashboardRole.ADMIN)
    proposal = _make_proposal(
        requester_user_id=requester_id,
        task_id=task_id,
        scope=DataScope.ADMIN_SCOPE,
    )
    created = await engine.create_approval_request(proposal=proposal, identity=requester)

    suspended = _identity(
        user_id=requester_id,
        role=DashboardRole.ADMIN,
        account_status="suspended",
    )
    with pytest.raises(ApprovalEngineError) as exc_get:
        await engine.get_approval(action_id=proposal.action_id, caller_identity=suspended)
    assert exc_get.value.status_code == 403

    with pytest.raises(ApprovalEngineError) as exc_list:
        await engine.list_approvals_for_task(task_id=task_id, caller_identity=suspended)
    assert exc_list.value.status_code == 403

    # Wrong-scope approver decision rejected
    approver_biz = _identity(user_id=uuid4(), role=DashboardRole.BUSINESS_ANALYST)
    with pytest.raises(ApprovalEngineError) as exc_dec:
        await engine.submit_decision(
            decision=ApprovalDecision(
                action_id=proposal.action_id,
                decision=ApprovalStatus.APPROVED,
                approver_user_id=approver_biz.user_id,
                expected_payload_hash=created.payload_hash,
                decided_at=datetime.now(UTC),
                correlation_id=created.correlation_id,
            ),
            approver_identity=approver_biz,
        )
    assert exc_dec.value.status_code == 403
