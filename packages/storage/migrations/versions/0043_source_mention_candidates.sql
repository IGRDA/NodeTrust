-- Bind new source-scoped candidates only inside the existing accepted-fact commit boundary.
CREATE TABLE public.source_mention_bindings (
    entity_id uuid NOT NULL REFERENCES public.entities(internal_id),
    claim_id uuid NOT NULL REFERENCES public.claims(claim_id),
    evidence_id uuid NOT NULL REFERENCES public.evidence_spans(evidence_id),
    document_version_id uuid NOT NULL REFERENCES public.document_versions(document_version_id),
    reference_field text NOT NULL CHECK (reference_field IN ('subject_ref', 'object_ref')),
    binding_version text NOT NULL CHECK (binding_version = 'source-mention-v1'),
    PRIMARY KEY (entity_id, claim_id, evidence_id)
);
ALTER TABLE public.source_mention_bindings OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.source_mention_bindings FROM PUBLIC, nodetrust_api, nodetrust_committer, nodetrust_planner;

DO $migration$
DECLARE
    definition text := pg_get_functiondef('public.commit_claimset(jsonb)'::regprocedure);
    marker text := '    FOR v_fact IN
        SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> ''fact_projections'')
    LOOP
        INSERT INTO public.entities';
    insertion text := $insert$
    -- Candidate identity is deliberately scoped to one retained document, never a name merge.
    FOR v_mention IN SELECT value FROM jsonb_array_elements(COALESCE(commit_batch -> 'entity_projections', '[]'::jsonb))
    LOOP
        IF v_mention ->> 'identity_state' IS DISTINCT FROM 'candidate'
           OR v_mention ->> 'binding_version' IS DISTINCT FROM 'source-mention-v1'
           OR v_mention ->> 'reference_field' NOT IN ('subject_ref', 'object_ref')
           OR COALESCE(length(btrim(v_mention ->> 'name')), 0) < 2
        THEN RAISE EXCEPTION 'invalid source-scoped candidate' USING ERRCODE = '23514'; END IF;
        SELECT value INTO v_claim FROM jsonb_array_elements(v_payload -> 'claims')
          WHERE value ->> 'claim_id' = v_mention ->> 'claim_id';
        IF v_claim IS NULL OR v_claim ->> 'extractor_version' <> 'workbench-1'
           OR v_claim #>> ARRAY[v_mention ->> 'reference_field', 'kind'] IS DISTINCT FROM 'mention'
           OR v_claim #>> ARRAY[v_mention ->> 'reference_field', 'mention_text'] IS DISTINCT FROM v_mention ->> 'name'
           OR NOT (v_claim -> 'evidence_ids' ? (v_mention ->> 'evidence_id'))
           OR NOT EXISTS (
             SELECT 1 FROM public.predicate_registry p
             WHERE p.predicate_id = v_claim ->> 'predicate'
             AND v_mention ->> 'type' = ANY(CASE WHEN v_mention ->> 'reference_field' = 'subject_ref' THEN p.subject_types ELSE p.object_types END)
           )
           OR NOT EXISTS (
             SELECT 1 FROM jsonb_array_elements(commit_batch -> 'fact_projections') f
             JOIN jsonb_array_elements(commit_batch -> 'decision_events') d ON d -> 'accepted_fact_refs' @> jsonb_build_array(f ->> 'fact_id')
             WHERE d ->> 'claim_id' = v_mention ->> 'claim_id' AND d ->> 'disposition' = 'accept'
               AND f -> 'evidence_ids' ? (v_mention ->> 'evidence_id')
               AND f ->> CASE WHEN v_mention ->> 'reference_field' = 'subject_ref' THEN 'subject_id' ELSE 'object_id' END = v_mention ->> 'entity_id'
           )
           OR NOT EXISTS (
             SELECT 1 FROM public.evidence_spans e WHERE e.evidence_id = (v_mention ->> 'evidence_id')::uuid
               AND e.document_version_id = (v_mention ->> 'document_version_id')::uuid
               AND e.entailment ->> 'verdict' = 'entailed'
           )
        THEN RAISE EXCEPTION 'candidate lacks signed, entailed naming and relationship evidence' USING ERRCODE = '23514'; END IF;
        IF EXISTS (SELECT 1 FROM public.entities e WHERE e.internal_id = (v_mention ->> 'entity_id')::uuid
           AND (e.type <> v_mention ->> 'type' OR e.identity_state <> 'candidate'
           OR NOT EXISTS (SELECT 1 FROM public.entity_aliases a JOIN public.evidence_spans span ON span.evidence_id = a.evidence_id
              WHERE a.entity_id = e.internal_id AND a.text = v_mention ->> 'name'
              AND span.document_version_id = (v_mention ->> 'document_version_id')::uuid)))
        THEN RAISE EXCEPTION 'candidate identity collides with existing knowledge' USING ERRCODE = '23514'; END IF;
        INSERT INTO public.entities(internal_id, type, identity_state, created_from)
          VALUES ((v_mention ->> 'entity_id')::uuid, v_mention ->> 'type', 'candidate', v_recorded_from)
          ON CONFLICT (internal_id) DO NOTHING;
        PERFORM public.commit_aliases(jsonb_build_array(jsonb_build_object(
          'alias_id', md5((v_mention ->> 'entity_id') || ':' || (v_mention ->> 'evidence_id'))::uuid,
          'entity_id', v_mention ->> 'entity_id', 'text', v_mention ->> 'name',
          'script', 'Zzzz', 'language', NULL, 'translit_key', NULL, 'translit_ruleset_version', NULL,
          'alias_type', 'local_language', 'valid_from', NULL, 'valid_to', NULL,
          'evidence_id', v_mention ->> 'evidence_id')));
    END LOOP;
$insert$;
BEGIN
    IF position(marker IN definition) = 0 THEN RAISE EXCEPTION 'candidate migration commit marker missing'; END IF;
    definition := replace(definition, '(SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(commit_batch)) <> 8',
        '(SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(commit_batch - ''entity_projections'')) <> 8');
    definition := replace(definition, '    v_semantic_claim_keys jsonb;', '    v_semantic_claim_keys jsonb;
    v_mention jsonb;');
    definition := replace(definition, marker, insertion || marker);
    definition := replace(definition, '    v_result := pg_catalog.jsonb_build_object(', $binding$
    INSERT INTO public.source_mention_bindings(entity_id, claim_id, evidence_id, document_version_id, reference_field, binding_version)
    SELECT (m ->> 'entity_id')::uuid, (m ->> 'claim_id')::uuid, (m ->> 'evidence_id')::uuid,
        (m ->> 'document_version_id')::uuid, m ->> 'reference_field', m ->> 'binding_version'
    FROM jsonb_array_elements(COALESCE(commit_batch -> 'entity_projections', '[]'::jsonb)) m
    ON CONFLICT DO NOTHING;
    v_result := pg_catalog.jsonb_build_object($binding$);
    EXECUTE definition;
END
$migration$;
