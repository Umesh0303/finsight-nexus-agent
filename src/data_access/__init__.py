"""Data access package (RLS-preserving, parameterized repositories)."""

from src.data_access.interfaces import SupabaseRepository
from src.data_access.supabase_repo import (
    ALLOWED_RESOURCES,
    SupabasePostgRESTRepository,
    SupabaseProfileStore,
)

__all__ = [
    "ALLOWED_RESOURCES",
    "SupabasePostgRESTRepository",
    "SupabaseProfileStore",
    "SupabaseRepository",
]
