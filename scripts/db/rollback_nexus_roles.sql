-- Phase 15 — Runtime Role Rollback (run AFTER scripts/db/rollback_agent_system.sql)
-- Drops only NEXUS-owned database roles; never uses CASCADE.

BEGIN;

DROP ROLE IF EXISTS nexus_worker_login;
DROP ROLE IF EXISTS nexus_api_login;
DROP ROLE IF EXISTS nexus_worker_role;
DROP ROLE IF EXISTS nexus_api_role;

COMMIT;
