"""API v1 endpoints for SHERLOCK fraud investigation case management."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from src.api.dependencies import get_identity_context
from src.fraud_cases.repository import InMemoryFraudCaseRepository
from src.fraud_cases.schemas import (
    CaseStatus,
    CustomerVerificationUpdateRequest,
    FraudCaseCreateRequest,
    FraudCaseReviewRequest,
    FraudInvestigationCase,
)
from src.fraud_cases.service import FraudCaseError, FraudCaseService
from src.identity.models import IdentityContext
from src.schemas.tasks import normalize_customer_id

router = APIRouter(prefix="/agent/fraud-cases", tags=["fraud-cases"])


def _get_fraud_case_service(request: Request) -> FraudCaseService:
    repo = getattr(request.app.state, "fraud_case_repository", None)
    if repo is None:
        repo = InMemoryFraudCaseRepository()
        request.app.state.fraud_case_repository = repo
    audit_service = getattr(request.app.state, "audit_service", None)
    return FraudCaseService(repository=repo, audit_service=audit_service)


@router.post("", response_model=FraudInvestigationCase, status_code=201)
async def create_fraud_case(
    body: FraudCaseCreateRequest,
    request: Request,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
) -> FraudInvestigationCase:
    """Create a fraud investigation case for human-in-the-loop review."""
    svc = _get_fraud_case_service(request)
    try:
        return await svc.create_case(body=body, identity=identity)
    except FraudCaseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.error_code) from exc


@router.get("", response_model=list[FraudInvestigationCase])
async def list_fraud_cases(
    request: Request,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
    customer_id: Annotated[str | None, Query()] = None,
    case_status: Annotated[CaseStatus | None, Query(alias="status")] = None,
) -> list[FraudInvestigationCase]:
    """List fraud investigation cases authorized for the caller."""
    svc = _get_fraud_case_service(request)
    normalized_customer_id: str | None = None
    if customer_id is not None:
        try:
            parsed = normalize_customer_id(customer_id)
            normalized_customer_id = str(parsed) if parsed is not None else None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        return await svc.list_cases(
            identity=identity, customer_id=normalized_customer_id, status=case_status
        )
    except FraudCaseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.error_code) from exc


@router.get("/{case_id}", response_model=FraudInvestigationCase)
async def get_fraud_case(
    case_id: str,
    request: Request,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
) -> FraudInvestigationCase:
    """Retrieve a fraud investigation case, its evidence, verification, and audit history."""
    svc = _get_fraud_case_service(request)
    try:
        return await svc.get_case(case_id=case_id, identity=identity)
    except FraudCaseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.error_code) from exc


@router.post("/{case_id}/verification", response_model=FraudInvestigationCase)
async def record_customer_verification(
    case_id: str,
    body: CustomerVerificationUpdateRequest,
    request: Request,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
) -> FraudInvestigationCase:
    """Record customer verification outreach or outcome separately from fraud decision."""
    svc = _get_fraud_case_service(request)
    try:
        return await svc.record_customer_verification(
            case_id=case_id, body=body, identity=identity
        )
    except FraudCaseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.error_code) from exc


@router.post("/{case_id}/review", response_model=FraudInvestigationCase)
async def review_fraud_case(
    case_id: str,
    body: FraudCaseReviewRequest,
    request: Request,
    identity: Annotated[IdentityContext, Depends(get_identity_context)],
) -> FraudInvestigationCase:
    """Submit an authenticated, idempotent human fraud review decision."""
    svc = _get_fraud_case_service(request)
    try:
        return await svc.submit_review(case_id=case_id, body=body, identity=identity)
    except FraudCaseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.error_code) from exc
