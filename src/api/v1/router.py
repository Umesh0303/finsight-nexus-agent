"""Root API v1 router."""

from fastapi import APIRouter

from src.api.v1 import actions, audit, health, tasks

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health.router)
api_v1_router.include_router(tasks.router)
api_v1_router.include_router(actions.router)
api_v1_router.include_router(audit.router)
