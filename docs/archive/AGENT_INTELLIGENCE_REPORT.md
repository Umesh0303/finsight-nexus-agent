# Agent Intelligence Report (Phase 3)

- **NEXUS (`src/agents/nexus/`):** Intent classification, deterministic/RBAC planning, parallel/sequential orchestration, `OrchestratorExecutionTrace`, and result aggregation verified.
- **FINN (`src/agents/finn/`):** Deterministic `Decimal` financial calculations, period/cashflow/balance/category analysis, and gateway-enforced field masking verified (synthetic fixtures locally).
- **SHERLOCK (`src/agents/sherlock/`):** Fraud alert/anomaly/velocity detection, risk scoring, and `admin`/`risk_analyst` isolation verified (synthetic fixtures locally).
- **ATLAS (`src/agents/atlas/`):** Segmentation, merchant performance, and business analytics verified for `admin`/`business_analyst` (synthetic fixtures locally).
- **LLM & RAG Clients:** Concrete `GeminiLLMClient` (`src/integrations/gemini_client.py`) and `HttpFinSightRAGClient` (`src/integrations/finsight_rag_client.py`) implemented and tested with `httpx.MockTransport` (fail-closed, zero synthetic fallback). Live API credentials remain unconfigured/untested.
