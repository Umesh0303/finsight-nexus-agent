"""External integration client interfaces (Gemini LLM & FinSight RAG API)."""

from typing import Any, Protocol


class LLMClient(Protocol):
    """Contract for Google Gemini structured-output and tool-calling client (Phase 3+)."""

    async def generate_structured(
        self, *, model: str, system_prompt: str, user_prompt: str, schema: type[Any]
    ) -> Any: ...


class FinSightRAGClient(Protocol):
    """Contract for authenticated FinSight AI RAG service client (Phase 11)."""

    async def query_knowledge_base(
        self, *, user_jwt: str, query: str, top_k: int = 5
    ) -> list[dict[str, Any]]: ...
