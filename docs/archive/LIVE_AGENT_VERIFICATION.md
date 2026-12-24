# Live Agent Verification (Fast-Track)

- **NEXUS (`src/agents/nexus/orchestrator.py`):** Offline orchestration verified with both synthetic fixtures (`contains_mock_data=True`) and mocked `PostgresReadOnlyToolSource` (`contains_mock_data=False`, `data_sources={"...": "supabase_rls"}`).
- **FINN:** Deterministic `Decimal` financial calculations + `PostgresReadOnlyToolSource` (`get_account_balances`, `get_transaction_history`) + `GeminiLLMClient` hook verified offline. **Live DB + Gemini:** Not verified.
- **SHERLOCK:** Fraud alert & transaction anomaly analysis + `admin`/`risk_analyst` isolation verified offline. **Live DB:** Not verified.
- **ATLAS:** Merchant analytics & customer segmentation verified offline for `admin`/`business_analyst`. **Live DB:** Not verified.
- **Gemini & FinSight RAG:** `GeminiLLMClient` & `HttpFinSightRAGClient` verified with `httpx.MockTransport`. **Live APIs:** Not verified (credentials not configured).
