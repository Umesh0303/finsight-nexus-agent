# API Integration Report

- **Endpoints Verified:** `GET /api/v1/health`, `GET /api/v1/ready`, `POST /api/v1/agent/tasks`, `GET /api/v1/agent/tasks/{task_id}`, `GET /api/v1/agent/tasks/{task_id}/events`, `GET /api/v1/agent/tasks/{task_id}/result`, `POST /api/v1/agent/tasks/{task_id}/cancel`, `GET /api/v1/audit/logs`, and `/api/v1/agent/actions/*`.
- **Customer ID Compatibility:** `AgentTaskCreateRequest.customer_id` now accepts both UUIDs and canonical `CUST-xxxx` codes (`normalize_customer_id`).
- **Frontend Integration (Phase 1):** **BLOCKED** in this workspace because the `FinSight AI` React/Vite frontend is in a separate repository (`..\FinSight AI`).
