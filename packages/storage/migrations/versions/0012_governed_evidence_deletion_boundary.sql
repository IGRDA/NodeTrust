-- CON-008 / INV-102: the sole privileged entry point for governed evidence deletion.
--
-- This migration intentionally installs the closed transaction boundary before
-- enabling destructive behavior.  Until the full dependency/re-adjudication and
-- recovery implementation is present, every valid request fails before mutation.

CREATE OR REPLACE FUNCTION public.governed_delete_evidence(deletion_request jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_evidence_id uuid;
    v_authority jsonb;
BEGIN
    IF pg_catalog.jsonb_typeof(deletion_request) <> 'object'
       OR (SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(deletion_request)) <> 3
       OR EXISTS (
            SELECT 1
            FROM pg_catalog.jsonb_object_keys(deletion_request) AS key_name
            WHERE key_name NOT IN ('authority', 'evidence_id', 'replacement_evidence_ids')
       )
       OR pg_catalog.jsonb_typeof(deletion_request -> 'authority') <> 'object'
       OR pg_catalog.jsonb_typeof(deletion_request -> 'replacement_evidence_ids') <> 'array'
    THEN
        RAISE EXCEPTION 'governed deletion request is not a closed object'
            USING ERRCODE = '23514';
    END IF;

    v_authority := deletion_request -> 'authority';
    IF (SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(v_authority)) <> 3
       OR EXISTS (
            SELECT 1
            FROM pg_catalog.jsonb_object_keys(v_authority) AS key_name
            WHERE key_name NOT IN ('class', 'reference', 'scope_category')
       )
       OR v_authority ->> 'class' NOT IN ('binding_order', 'binding_licence_duty')
       OR NULLIF(v_authority ->> 'reference', '') IS NULL
       OR NULLIF(v_authority ->> 'scope_category', '') IS NULL
    THEN
        RAISE EXCEPTION 'governed deletion authority is not binding and validated'
            USING ERRCODE = '23514';
    END IF;

    BEGIN
        v_evidence_id := (deletion_request ->> 'evidence_id')::uuid;
        PERFORM 1
        FROM public.evidence_spans
        WHERE evidence_id = v_evidence_id
        FOR UPDATE;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION 'governed deletion evidence identifier is invalid'
            USING ERRCODE = '23514';
    END;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'governed deletion evidence is not retained'
            USING ERRCODE = '23503';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_catalog.jsonb_array_elements_text(deletion_request -> 'replacement_evidence_ids')
        WHERE value !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
    ) THEN
        RAISE EXCEPTION 'governed deletion replacement evidence identifiers are invalid'
            USING ERRCODE = '23514';
    END IF;

    RAISE EXCEPTION 'governed deletion cannot proceed before dependency re-adjudication is installed'
        USING ERRCODE = '0A000';
END
$function$;

ALTER FUNCTION public.governed_delete_evidence(jsonb)
    OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.governed_delete_evidence(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.governed_delete_evidence(jsonb) TO nodetrust_committer;
