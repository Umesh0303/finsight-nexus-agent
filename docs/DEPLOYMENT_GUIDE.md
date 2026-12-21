# Deployment Guide (Render Staging)

- **Web Service (Current Safe Mode):** Docker (`Dockerfile`, set `PORT=8000`) or Native Python (`uvicorn src.main:app --host 0.0.0.0 --port $PORT`), `PERSISTENCE_BACKEND=memory`, `ENVIRONMENT=staging`, `CORS_ALLOWED_ORIGINS='["https://finsight-ai-1054.ai.studio"]'`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_JWT_AUDIENCE="authenticated"`, Health Check `/api/v1/health`.
- **Background Worker (Future M4 after DB Gate):** `python -m src.worker` with `PERSISTENCE_BACKEND=postgres` and least-privilege `nexus_worker_role` `DATABASE_URL`.
- **Do Not Enable** `PERSISTENCE_BACKEND=postgres` or live financial write actions until owner database and security approvals are completed.
