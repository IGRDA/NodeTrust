-- CTR-002: aliases use the same database-owned write boundary as facts.

CREATE OR REPLACE FUNCTION public.commit_aliases(alias_batch jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_alias jsonb;
    v_count integer := 0;
BEGIN
    IF pg_catalog.jsonb_typeof(alias_batch) <> 'array' THEN
        RAISE EXCEPTION 'aliases must be an array' USING ERRCODE = '23514';
    END IF;

    FOR v_alias IN SELECT value FROM pg_catalog.jsonb_array_elements(alias_batch)
    LOOP
        IF pg_catalog.jsonb_typeof(v_alias) <> 'object'
           OR NOT v_alias ?& ARRAY['alias_id', 'entity_id', 'text', 'script', 'alias_type', 'evidence_id']
           OR (SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(v_alias)) <> 11
        THEN
            RAISE EXCEPTION 'alias is not the closed CTR-002 boundary' USING ERRCODE = '23514';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM public.entities WHERE internal_id = (v_alias ->> 'entity_id')::uuid
        ) OR NOT EXISTS (
            SELECT 1 FROM public.evidence_spans WHERE evidence_id = (v_alias ->> 'evidence_id')::uuid
        ) THEN
            RAISE EXCEPTION 'alias entity or evidence is not resolvable' USING ERRCODE = '23514';
        END IF;
        INSERT INTO public.entity_aliases (
            alias_id, entity_id, text, script, language, translit_key, translit_ruleset_version,
            alias_type, valid_from, valid_to, evidence_id
        ) VALUES (
            (v_alias ->> 'alias_id')::uuid, (v_alias ->> 'entity_id')::uuid,
            v_alias ->> 'text', v_alias ->> 'script', NULLIF(v_alias ->> 'language', ''),
            NULLIF(v_alias ->> 'translit_key', ''), NULLIF(v_alias ->> 'translit_ruleset_version', ''),
            v_alias ->> 'alias_type', NULLIF(v_alias ->> 'valid_from', '')::date,
            NULLIF(v_alias ->> 'valid_to', '')::date, (v_alias ->> 'evidence_id')::uuid
        ) ON CONFLICT ON CONSTRAINT entity_aliases_entity_text_type_valid_from_key DO NOTHING;
        v_count := v_count + 1;
    END LOOP;
    RETURN pg_catalog.jsonb_build_object('status', 'committed', 'alias_count', v_count);
END
$function$;

ALTER FUNCTION public.commit_aliases(jsonb) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.commit_aliases(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.commit_aliases(jsonb) TO nodetrust_committer;
