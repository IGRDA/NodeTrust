-- CTR-001 / FR-109: an entity kind is a closed enum.
--
-- `003` stored every company as 'organization', which is not a value CTR-001 permits, so no
-- client could style a node by its kind and CTR-036/037's typed `entity_type` could never be
-- served. This migration renames the stored values, closes the column, and reissues the GLEIF
-- write door so it cannot reintroduce the drift.

UPDATE public.entities SET type = 'Company' WHERE type = 'organization';

ALTER TABLE public.entities
    ADD CONSTRAINT entities_type_is_ctr_001 CHECK (type IN (
        'Company', 'Person', 'Address', 'BankAccount', 'PhoneNumber',
        'RegistrationId', 'RiskTopic', 'Jurisdiction', 'CompanyGroup'
    ));

-- Reissued verbatim from 0023 apart from the two entity-kind literals.
CREATE OR REPLACE FUNCTION public.commit_gleif_seed(seed_batch jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_record jsonb;
    v_alias jsonb;
    v_relationship jsonb;
    v_source_id uuid;
    v_document_id uuid;
    v_document_version_id uuid;
    v_entity_id uuid;
    v_rows integer;
    v_new_entities integer := 0;
    v_new_facts integer := 0;
BEGIN
    IF pg_catalog.jsonb_typeof(seed_batch) <> 'array' THEN
        RAISE EXCEPTION 'GLEIF seed batch must be an array' USING ERRCODE = '23514';
    END IF;
    FOR v_record IN SELECT value FROM pg_catalog.jsonb_array_elements(seed_batch)
    LOOP
        IF pg_catalog.jsonb_typeof(v_record) <> 'object'
           OR NOT v_record ?& ARRAY['source_id','document_id','document_version_id','entity_id','lei','content_digest','fetched_at','aliases','relationships']
        THEN
            RAISE EXCEPTION 'GLEIF seed record is malformed' USING ERRCODE = '23514';
        END IF;
        v_source_id := (v_record ->> 'source_id')::uuid;
        v_document_id := (v_record ->> 'document_id')::uuid;
        v_document_version_id := (v_record ->> 'document_version_id')::uuid;
        v_entity_id := (v_record ->> 'entity_id')::uuid;
        INSERT INTO public.sources(source_id, kind, authority_profile, licence, terms_url, source_key, source_version, record)
        VALUES (v_source_id, 'registry', '{"authority":"GLEIF public LEI register"}'::jsonb, 'CC0-1.0',
                'https://www.gleif.org/en/about/open-data', 'gleif', 1, '{"adapter":"gleif"}'::jsonb)
        ON CONFLICT (source_id) DO NOTHING;
        INSERT INTO public.documents(document_id, source_id, url, first_seen_at)
        VALUES (v_document_id, v_source_id, 'https://api.gleif.org/api/v1/lei-records/' || (v_record ->> 'lei'),
                (v_record ->> 'fetched_at')::timestamptz)
        ON CONFLICT (document_id) DO NOTHING;
        INSERT INTO public.document_versions(document_version_id, document_id, sha256, blob_path, fetched_at,
            published_at, retrieval_method, http_status, source_id, content_digest, blob_ref, record)
        VALUES (v_document_version_id, v_document_id, v_record ->> 'content_digest',
                'gleif/' || (v_record ->> 'content_digest'), (v_record ->> 'fetched_at')::timestamptz,
                NULL, 'gleif-rest-json', 200, v_source_id, v_record ->> 'content_digest',
                'gleif/' || (v_record ->> 'content_digest'), v_record)
        ON CONFLICT (document_version_id) DO NOTHING;
        INSERT INTO public.entities(internal_id, type, identity_state, created_from, created_to)
        VALUES (v_entity_id, 'Company', 'resolved', (v_record ->> 'fetched_at')::timestamptz, NULL)
        ON CONFLICT (internal_id) DO NOTHING;
        GET DIAGNOSTICS v_rows = ROW_COUNT;
        v_new_entities := v_new_entities + v_rows;
        FOR v_alias IN SELECT value FROM pg_catalog.jsonb_array_elements(v_record -> 'aliases')
        LOOP
            INSERT INTO public.evidence_spans(evidence_id, document_version_id, start_offset, end_offset, quoted_text,
                original_language, original_script, translated_text, translation_provenance, entailment, independence_group,
                derives_from_evidence_id, source_id, record)
            VALUES ((v_alias ->> 'evidence_id')::uuid, v_document_version_id,
                (v_alias #>> '{span,start}')::integer, (v_alias #>> '{span,end}')::integer, v_alias ->> 'quoted_text',
                NULLIF(v_alias ->> 'language', ''), v_alias ->> 'script', NULL, NULL,
                '{"verdict":"entailed","method":"gleif-json-pointer-v1"}'::jsonb, 'gleif:' || (v_record ->> 'lei'),
                NULL, v_source_id, v_alias)
            ON CONFLICT (evidence_id) DO NOTHING;
            INSERT INTO public.entity_aliases(alias_id, entity_id, text, script, language, translit_key,
                translit_ruleset_version, alias_type, valid_from, valid_to, evidence_id)
            VALUES ((v_alias ->> 'alias_id')::uuid, v_entity_id, v_alias ->> 'text', v_alias ->> 'script',
                NULLIF(v_alias ->> 'language', ''), NULL, NULL, v_alias ->> 'alias_type', NULL, NULL,
                (v_alias ->> 'evidence_id')::uuid)
            ON CONFLICT ON CONSTRAINT entity_aliases_entity_text_type_valid_from_key DO NOTHING;
        END LOOP;
        FOR v_relationship IN SELECT value FROM pg_catalog.jsonb_array_elements(v_record -> 'relationships')
        LOOP
            INSERT INTO public.entities(internal_id, type, identity_state, created_from, created_to)
            VALUES ((v_relationship ->> 'object_id')::uuid, 'Company', 'placeholder',
                    (v_record ->> 'fetched_at')::timestamptz, NULL)
            ON CONFLICT (internal_id) DO NOTHING;
            INSERT INTO public.evidence_spans(evidence_id, document_version_id, start_offset, end_offset, quoted_text,
                original_language, original_script, translated_text, translation_provenance, entailment, independence_group,
                derives_from_evidence_id, source_id, record)
            VALUES ((v_relationship ->> 'evidence_id')::uuid, v_document_version_id,
                (v_relationship #>> '{span,start}')::integer, (v_relationship #>> '{span,end}')::integer,
                v_relationship ->> 'quoted_text', NULL, 'Latn', NULL, NULL,
                '{"verdict":"entailed","method":"gleif-json-pointer-v1"}'::jsonb, 'gleif:' || (v_record ->> 'lei'),
                NULL, v_source_id, v_relationship)
            ON CONFLICT (evidence_id) DO NOTHING;
            INSERT INTO public.fact_versions(fact_id, version_no, subject_id, predicate, object_id, qualifiers,
                valid_from, valid_to, date_unknown_reason, recorded_from, recorded_to, status, percentage,
                percentage_unknown_reason, currency, retirement_evidence_id, policy_version, extractor_version,
                taxonomy_version, run_id, semantic_artifact_digest, semantic_claim_key, claim_id, decision_id, record)
            VALUES ((v_relationship ->> 'fact_id')::uuid, 1, v_entity_id, v_relationship ->> 'predicate',
                (v_relationship ->> 'object_id')::uuid,
                pg_catalog.jsonb_build_object('percentage_unknown_reason', v_relationship ->> 'percentage_unknown_reason'),
                NULL, NULL, 'GLEIF did not publish a relationship effective date.', (v_record ->> 'fetched_at')::timestamptz,
                NULL, 'accepted', NULL, v_relationship ->> 'percentage_unknown_reason', NULL, NULL,
                'gleif-structured-v1', 'gleif-json-pointer-v1', 'gleif-v1', NULL,
                v_record ->> 'content_digest', v_relationship ->> 'fact_id', NULL, NULL, v_relationship)
            ON CONFLICT (fact_id, version_no) DO NOTHING;
            GET DIAGNOSTICS v_rows = ROW_COUNT;
            v_new_facts := v_new_facts + v_rows;
            INSERT INTO public.fact_evidence(fact_id, version_no, evidence_id)
            VALUES ((v_relationship ->> 'fact_id')::uuid, 1, (v_relationship ->> 'evidence_id')::uuid)
            ON CONFLICT DO NOTHING;
        END LOOP;
    END LOOP;
    RETURN pg_catalog.jsonb_build_object('status', 'committed', 'new_entities', v_new_entities, 'new_facts', v_new_facts);
END
$function$;

ALTER FUNCTION public.commit_gleif_seed(jsonb) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.commit_gleif_seed(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.commit_gleif_seed(jsonb) TO nodetrust_committer;
