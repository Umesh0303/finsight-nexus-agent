# Phase 29.3 — Staging Configuration Reference

| Variable | Type | Required in Staging Mode | Description & Isolation Rule |
| --- | --- | --- | --- |
| `STAGING_ENVIRONMENT` | `str` (`"staging"`) | Yes | Must equal `"staging"` to activate isolated staging DB resolution; cannot be combined with `ENVIRONMENT=production`. |
| `STAGING_PROJECT_REF` | `str` | Yes | Explicit Supabase project reference (`^[a-z0-9-]{4,63}$`). Must not equal `ncfzjltffljconwihvpk` and must match any Supabase project ref extracted from staging DSNs. |
| `STAGING_ALLOWED_DB_NAME` | `str` | Yes | Expected PostgreSQL database name (e.g., `postgres`). Parsed DSN database name must match exactly. |
| `STAGING_DATABASE_URL` | `SecretStr` | Yes | API staging connection string (`nexus_api_login`). Never falls back to `DATABASE_URL`. |
| `STAGING_WORKER_DATABASE_URL` | `SecretStr` | Yes (when `TASK_EXECUTION_MODE=worker`) | Worker staging connection string (`nexus_worker_login`). Must differ from `STAGING_DATABASE_URL` and never fall back to `STAGING_DATABASE_URL`, `WORKER_DATABASE_URL`, or `DATABASE_URL`. |

## Git & Secret Hygiene

- `.gitignore` excludes `.env`, `.env.*`, `*.pem`, `*.key`, `*credentials*.json`, `secrets/`, and `backups/` while preserving `!.env.example`.
- `.env.example` contains placeholders only.
