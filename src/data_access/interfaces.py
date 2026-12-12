"""Database and RLS-preserving repository interfaces (implemented in Phase 2)."""

from typing import Any, Protocol


class SupabaseRepository(Protocol):
    """Contract for parameterized, RLS-preserving database access (no raw SQL)."""

    async def health_ping(self) -> bool: ...

    async def fetch_scoped(
        self, *, user_jwt: str, resource: str, filters: dict[str, Any]
    ) -> list[dict[str, Any]]: ...
