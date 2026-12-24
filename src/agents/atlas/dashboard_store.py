"""Repository for storing and retrieving generated ATLAS interactive dashboards."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from src.agents.atlas.schemas import AtlasDashboardContract


class DashboardRepository(Protocol):
    """Repository interface for ATLAS dashboard persistence."""

    async def save(
        self,
        dashboard: AtlasDashboardContract,
        *,
        generated_by: UUID | None = None,
        generated_by_role: str = "admin",
    ) -> None: ...

    async def get(self, dashboard_id: str) -> AtlasDashboardContract | None: ...


class InMemoryDashboardRepository:
    """Thread-safe/async-friendly in-memory store for ATLAS dashboard contracts."""

    def __init__(self) -> None:
        self._dashboards: dict[str, AtlasDashboardContract] = {}

    async def save(
        self,
        dashboard: AtlasDashboardContract,
        *,
        generated_by: UUID | None = None,
        generated_by_role: str = "admin",
    ) -> None:
        """Persist a generated dashboard contract by its dashboard_id."""
        _ = (generated_by, generated_by_role)
        self._dashboards[dashboard.dashboard_id] = dashboard

    async def get(self, dashboard_id: str) -> AtlasDashboardContract | None:
        """Retrieve a previously generated dashboard contract."""
        return self._dashboards.get(dashboard_id)

    async def list_recent(self, *, limit: int = 20) -> list[AtlasDashboardContract]:
        """List recent dashboards ordered newest-first."""
        items = list(self._dashboards.values())
        items.sort(key=lambda d: d.generated_at, reverse=True)
        return items[:limit]
