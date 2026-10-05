-- FR-101/102/104/106: one SECURITY DEFINER door for every curated-corpus source.
--
-- `commit_gleif_seed` is shaped around one GLEIF record at a time and cannot express an
-- address node, a person, or a designation. Rather than widen a tested door until it fits
-- four sources, this adds a general one that takes an already-normalised batch. The Producer
-- still holds no database handle; only the Committer may execute this.

CREATE OR REPLACE FUNCTION public.commit_corpus_batch(batch jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_item jsonb;
    v_rows integer;
    v_new_entities integer := 0;
    v_new_aliases integer := 0;
    v_new_facts integer := 0;
BEGIN
    FOR v_item IN SELECT value FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'sources', '[]'::jsonb))
    LOOP
        INSERT INTO public.sources(source_id, kind, name, terms_url, robots_url, licence,
            retention_class, independence_group, valid_from, valid_to)
        VALUES ((v_item ->> 'source_id')::uuid, v_item ->> 'kind', v_item ->> 'name',
                v_item ->> 'terms_url', v_item ->> 'robots_url', v_item ->> 'licence',
                COALESCE(v_item ->> 'retention_class', 'public'),
                v_item ->> 'independence_group',
                (v_item ->> 'valid_from')::timestamptz, NULL)
        ON CONFLICT (source_id) DO NOTHING;
    END LOOP;

    FOR v_item IN SELECT value FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'documents', '[]'::jsonb))
    LOOP
        INSERT INTO public.documents(document_id, source_id, url, first_seen_at)
        VALUES ((v_item ->> 'document_id')::uuid, (v_item ->> 'source_id')::uuid,
                v_item ->> 'url', (v_item ->> 'fetched_at')::timestamptz)
        ON CONFLICT (document_id) DO NOTHING;
        INSERT INTO public.document_versions(document_version_id, document_id, sha256, blob_path,
            fetched_at, published_at, retrieval_method, http_status, source_id, content_digest,
            blob_ref, record)
        VALUES ((v_item ->> 'document_version_id')::uuid, (v_item ->> 'document_id')::uuid,
                v_item ->> 'sha256', v_item ->> 'blob_path', (v_item ->> 'fetched_at')::timestamptz,
                NULL, v_item ->> 'retrieval_method', 200, (v_item ->> 'source_id')::uuid,
                v_item ->> 'sha256', v_item ->> 'blob_path', COALESCE(v_item -> 'record', '{}'::jsonb))
        ON CONFLICT (document_version_id) DO NOTHING;
    END LOOP;

    FOR v_item IN SELECT value FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'entities', '[]'::jsonb))
    LOOP
        INSERT INTO public.entities(internal_id, type, identity_state, created_from, created_to)
        VALUES ((v_item ->> 'entity_id')::uuid, v_item ->> 'type',
                COALESCE(v_item ->> 'identity_state', 'resolved'),
                (v_item ->> 'created_from')::timestamptz, NULL)
        ON CONFLICT (internal_id) DO NOTHING;
        GET DIAGNOSTICS v_rows = ROW_COUNT;
        v_new_entities := v_new_entities + v_rows;
    END LOOP;

    FOR v_item IN SELECT value FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'evidence', '[]'::jsonb))
    LOOP
        INSERT INTO public.evidence_spans(evidence_id, document_version_id, start_offset, end_offset,
            quoted_text, original_language, original_script, translated_text, translation_provenance,
            entailment, independence_group, derives_from_evidence_id, source_id, record)
        VALUES ((v_item ->> 'evidence_id')::uuid, (v_item ->> 'document_version_id')::uuid,
                (v_item ->> 'start')::integer, (v_item ->> 'end')::integer, v_item ->> 'quoted_text',
                NULLIF(v_item ->> 'language', ''), COALESCE(v_item ->> 'script', 'Latn'), NULL, NULL,
                pg_catalog.jsonb_build_object('verdict', 'entailed', 'method',
                    COALESCE(v_item ->> 'method', 'structured-extraction-v1')),
                v_item ->> 'independence_group', NULL, (v_item ->> 'source_id')::uuid, v_item)
        ON CONFLICT (evidence_id) DO NOTHING;
    END LOOP;

    FOR v_item IN SELECT value FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'aliases', '[]'::jsonb))
    LOOP
        INSERT INTO public.entity_aliases(alias_id, entity_id, text, script, language, translit_key,
            translit_ruleset_version, alias_type, valid_from, valid_to, evidence_id)
        VALUES ((v_item ->> 'alias_id')::uuid, (v_item ->> 'entity_id')::uuid, v_item ->> 'text',
                v_item ->> 'script', NULLIF(v_item ->> 'language', ''), NULL, NULL,
                v_item ->> 'alias_type', (v_item ->> 'valid_from')::date,
                (v_item ->> 'valid_to')::date, (v_item ->> 'evidence_id')::uuid)
        ON CONFLICT ON CONSTRAINT entity_aliases_entity_text_type_valid_from_key DO NOTHING;
        GET DIAGNOSTICS v_rows = ROW_COUNT;
        v_new_aliases := v_new_aliases + v_rows;
    END LOOP;

    FOR v_item IN SELECT value FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'facts', '[]'::jsonb))
    LOOP
        INSERT INTO public.fact_versions(fact_id, version_no, subject_id, predicate, object_id,
            qualifiers, valid_from, valid_to, date_unknown_reason, recorded_from, recorded_to,
            status, percentage, percentage_unknown_reason, currency, retirement_evidence_id,
            policy_version, extractor_version, taxonomy_version, run_id, semantic_artifact_digest,
            semantic_claim_key, claim_id, decision_id, record)
        VALUES ((v_item ->> 'fact_id')::uuid, 1, (v_item ->> 'subject_id')::uuid,
                v_item ->> 'predicate', (v_item ->> 'object_id')::uuid,
                COALESCE(v_item -> 'qualifiers', '{}'::jsonb),
                (v_item ->> 'valid_from')::date, NULL,
                CASE WHEN v_item ->> 'valid_from' IS NULL
                     THEN COALESCE(v_item ->> 'date_unknown_reason',
                                   'The register did not publish an effective date.')
                     ELSE NULL END,
                (v_item ->> 'recorded_from')::timestamptz, NULL, 'accepted',
                (v_item ->> 'percentage')::numeric,
                CASE WHEN v_item ->> 'percentage' IS NULL
                     THEN COALESCE(v_item ->> 'percentage_unknown_reason',
                                   'This relationship does not express an ownership share.')
                     ELSE NULL END,
                NULL, NULL,
                COALESCE(v_item ->> 'policy_version', 'corpus-structured-v1'),
                COALESCE(v_item ->> 'extractor_version', 'structured-extraction-v1'),
                'corpus-2026.09.1', NULL,
                v_item ->> 'artifact_digest', v_item ->> 'claim_key', NULL, NULL, v_item)
        ON CONFLICT (fact_id, version_no) DO NOTHING;
        GET DIAGNOSTICS v_rows = ROW_COUNT;
        v_new_facts := v_new_facts + v_rows;
        INSERT INTO public.fact_evidence(fact_id, version_no, evidence_id)
        VALUES ((v_item ->> 'fact_id')::uuid, 1, (v_item ->> 'evidence_id')::uuid)
        ON CONFLICT DO NOTHING;
    END LOOP;

    RETURN pg_catalog.jsonb_build_object(
        'status', 'committed',
        'new_entities', v_new_entities,
        'new_aliases', v_new_aliases,
        'new_facts', v_new_facts);
END
$function$;

ALTER FUNCTION public.commit_corpus_batch(jsonb) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.commit_corpus_batch(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.commit_corpus_batch(jsonb) TO nodetrust_committer;
