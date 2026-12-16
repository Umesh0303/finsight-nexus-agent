# Phase 10 M2 Audit Record - Shared Supabase RLS and Roles

**Status:** **BLOCKED / NOT STARTED**
**Evidence date:** 2026-12-14

## Evidence reviewed

The roadmap and security design describe least-privilege `nexus_api_role` and
`nexus_worker_role`, row-level security, and a scoped profile-status RPC.
Repository inspection found no M2 migration or live evidence for these
controls. Current identity resolution verifies JWT claims and reads the
existing profile through the configured profile store; this is not proof of
NEXUS-specific Supabase roles, policies, or RPC hardening.

No Supabase connection or database operation was made for this audit.

## Open risks

- No database-backed RLS policy verification or cross-user negative tests.
- No proof of restricted grants, function `search_path`, or function execute
  permissions for the proposed profile RPC.
- No live worker identity/claim propagation test.
- M1 backup/restore and explicit shared-project authorization are incomplete.

## Exit gate

**BLOCKED.** Do not create or alter shared-project objects until M1 is
approved. After that, require an approved isolated test target, reviewed
migration, least-privilege review, and passing RLS/role negative tests.
