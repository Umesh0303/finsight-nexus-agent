"""Identity and authentication interfaces (implemented in Phase 2)."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Trusted server-resolved user identity and role from public.profiles."""

    user_id: UUID
    role: str
    account_status: str


class IdentityResolver(Protocol):
    """Contract for verifying Supabase JWTs and resolving canonical DB roles."""

    async def resolve_from_bearer_token(self, token: str) -> AuthenticatedUser: ...
