-- Phase 18.2: Harden PUBLIC EXECUTE privileges on audited public functions
-- Preserves all triggers, RAG document updates, and authenticated RLS policies.
-- FOR OWNER REVIEW ONLY — DO NOT EXECUTE AGAINST REMOTE SUPABASE WITHOUT APPROVAL.

BEGIN;

-- 1. Trigger function for public.rag_documents (triggers do not need PUBLIC EXECUTE)
DO $$
BEGIN
    IF to_regprocedure('public.handle_rag_document_updated_at()') IS NOT NULL THEN
        REVOKE ALL ON FUNCTION public.handle_rag_document_updated_at() FROM PUBLIC;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON FUNCTION public.handle_rag_document_updated_at() FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON FUNCTION public.handle_rag_document_updated_at() FROM authenticated;
        END IF;
    END IF;
END
$$;

-- 2. Customer ID normalizer (used by authenticated RLS policies; anon/PUBLIC not needed)
DO $$
BEGIN
    IF to_regprocedure('public.normalize_canonical_customer_id(text)') IS NOT NULL THEN
        REVOKE ALL ON FUNCTION public.normalize_canonical_customer_id(text) FROM PUBLIC;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON FUNCTION public.normalize_canonical_customer_id(text) FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            GRANT EXECUTE ON FUNCTION public.normalize_canonical_customer_id(text) TO authenticated;
        END IF;
    END IF;
END
$$;

-- 3. Authenticated customer ID resolver (used by authenticated RLS policies; anon/PUBLIC not needed)
DO $$
BEGIN
    IF to_regprocedure('public.current_authenticated_customer_id()') IS NOT NULL THEN
        REVOKE ALL ON FUNCTION public.current_authenticated_customer_id() FROM PUBLIC;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON FUNCTION public.current_authenticated_customer_id() FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            GRANT EXECUTE ON FUNCTION public.current_authenticated_customer_id() TO authenticated;
        END IF;
    END IF;
END
$$;

COMMIT;
