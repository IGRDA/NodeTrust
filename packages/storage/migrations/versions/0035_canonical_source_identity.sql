-- CTR-023: one source identity, written the same way by every commit door.
--
-- `commit_claimset` treats `sources.record` as immutable and rejects a batch whose record
-- differs from the stored one. `commit_corpus_batch` (0030) wrote its own ad-hoc shape, so the
-- research loop could never commit against a seeded source — the guard was right and the two
-- doors were wrong. This migration rewrites the seeded rows into the canonical CTR-023 record
-- and reissues the corpus door to write the same shape and the same derived columns.

WITH canonical(source_id, kind, record) AS (
  VALUES
    ('f1459b3a-e997-58b1-8803-18d1abc3272e'::uuid, 'registry', $json${"adapter": {"adapter_id": "gleif", "adapter_version": "1.0.0", "transport": "https"}, "coverage": {"jurisdiction_scope": "explicit", "jurisdiction_unknown_reason": null, "jurisdictions": ["GLOBAL"], "language_unknown_reason": null, "languages": ["en"]}, "eligibility": {"policy_version": "source-policy-1", "producer_use": "evidence", "reason": "Public official register approved for evidence.", "source_class": "primary"}, "independence": {"assessment_method": "declared", "derivation": "origin", "derived_from_source_ids": [], "independence_group": "gleif", "origin_source_ids": ["f1459b3a-e997-58b1-8803-18d1abc3272e"], "policy_version": "independence-policy-1", "source_family": "gleif", "state": "known", "unknown_reason": null}, "kind": "registry", "legal": {"access": {"classification": "public", "content_login_required": false, "terms_url": "https://www.gleif.org/en/meta/gleif-data-licensing"}, "licence": {"attribution_required": true, "identifier": "CC0-1.0", "name": "Creative Commons CC0 1.0", "redistribution": "citation_only", "retention": "project_lifetime", "state": "known", "terms_url": "https://www.gleif.org/en/meta/gleif-data-licensing", "unknown_reason": null}, "robots": {"checked_at": null, "state": "not_applicable", "unknown_reason": null, "user_agent": null}, "terms": {"reviewed_at": "2026-01-01T00:00:00Z", "status": "accepted", "unknown_reason": null, "url": "https://www.gleif.org/en/meta/gleif-data-licensing", "version": "2026-01"}}, "name": "GLEIF Level 1 and Level 2", "predicate_authority": [{"authority": "authoritative", "predicate": "DIRECT_PARENT_OF"}, {"authority": "authoritative", "predicate": "ULTIMATE_PARENT_OF"}, {"authority": "authoritative", "predicate": "REGISTERED_AT"}, {"authority": "authoritative", "predicate": "HEADQUARTERED_AT"}], "source_id": "f1459b3a-e997-58b1-8803-18d1abc3272e", "source_key": "gleif", "source_version": 1, "status": {"reason": null, "state": "active"}, "validity": {"valid_from": "2026-01-01T00:00:00Z", "valid_from_unknown_reason": null, "valid_to": null, "valid_to_state": "open", "valid_to_unknown_reason": null}}$json$::jsonb),
    ('7b3b9620-3956-5121-b6a3-a8e566b996f9'::uuid, 'filing_system', $json${"adapter": {"adapter_id": "sec", "adapter_version": "1.0.0", "transport": "https"}, "coverage": {"jurisdiction_scope": "explicit", "jurisdiction_unknown_reason": null, "jurisdictions": ["US"], "language_unknown_reason": null, "languages": ["en"]}, "eligibility": {"policy_version": "source-policy-1", "producer_use": "evidence", "reason": "Public official register approved for evidence.", "source_class": "primary"}, "independence": {"assessment_method": "declared", "derivation": "origin", "derived_from_source_ids": [], "independence_group": "sec", "origin_source_ids": ["7b3b9620-3956-5121-b6a3-a8e566b996f9"], "policy_version": "independence-policy-1", "source_family": "sec", "state": "known", "unknown_reason": null}, "kind": "filing_system", "legal": {"access": {"classification": "public", "content_login_required": false, "terms_url": "https://www.sec.gov/os/webmaster-faq#developers"}, "licence": {"attribution_required": true, "identifier": "public-domain", "name": "US Government public domain", "redistribution": "citation_only", "retention": "project_lifetime", "state": "known", "terms_url": "https://www.sec.gov/os/webmaster-faq#developers", "unknown_reason": null}, "robots": {"checked_at": null, "state": "not_applicable", "unknown_reason": null, "user_agent": null}, "terms": {"reviewed_at": "2026-01-01T00:00:00Z", "status": "accepted", "unknown_reason": null, "url": "https://www.sec.gov/os/webmaster-faq#developers", "version": "2026-01"}}, "name": "SEC EDGAR ownership filings", "predicate_authority": [{"authority": "authoritative", "predicate": "DIRECTOR_OF"}, {"authority": "authoritative", "predicate": "OFFICER_OF"}], "source_id": "7b3b9620-3956-5121-b6a3-a8e566b996f9", "source_key": "sec", "source_version": 1, "status": {"reason": null, "state": "active"}, "validity": {"valid_from": "2026-01-01T00:00:00Z", "valid_from_unknown_reason": null, "valid_to": null, "valid_to_state": "open", "valid_to_unknown_reason": null}}$json$::jsonb),
    ('7d43e402-8a4d-5ace-945f-b8189daad443'::uuid, 'registry', $json${"adapter": {"adapter_id": "ofac", "adapter_version": "1.0.0", "transport": "https"}, "coverage": {"jurisdiction_scope": "explicit", "jurisdiction_unknown_reason": null, "jurisdictions": ["US"], "language_unknown_reason": null, "languages": ["en"]}, "eligibility": {"policy_version": "source-policy-1", "producer_use": "evidence", "reason": "Public official register approved for evidence.", "source_class": "primary"}, "independence": {"assessment_method": "declared", "derivation": "origin", "derived_from_source_ids": [], "independence_group": "ofac", "origin_source_ids": ["7d43e402-8a4d-5ace-945f-b8189daad443"], "policy_version": "independence-policy-1", "source_family": "ofac", "state": "known", "unknown_reason": null}, "kind": "registry", "legal": {"access": {"classification": "public", "content_login_required": false, "terms_url": "https://ofac.treasury.gov/"}, "licence": {"attribution_required": true, "identifier": "public-domain", "name": "US Government public domain", "redistribution": "citation_only", "retention": "project_lifetime", "state": "known", "terms_url": "https://ofac.treasury.gov/", "unknown_reason": null}, "robots": {"checked_at": null, "state": "not_applicable", "unknown_reason": null, "user_agent": null}, "terms": {"reviewed_at": "2026-01-01T00:00:00Z", "status": "accepted", "unknown_reason": null, "url": "https://ofac.treasury.gov/", "version": "2026-01"}}, "name": "OFAC Specially Designated Nationals list", "predicate_authority": [{"authority": "authoritative", "predicate": "DESIGNATED_BY"}, {"authority": "authoritative", "predicate": "OWNED_OR_CONTROLLED_BY"}], "source_id": "7d43e402-8a4d-5ace-945f-b8189daad443", "source_key": "ofac", "source_version": 1, "status": {"reason": null, "state": "active"}, "validity": {"valid_from": "2026-01-01T00:00:00Z", "valid_from_unknown_reason": null, "valid_to": null, "valid_to_state": "open", "valid_to_unknown_reason": null}}$json$::jsonb)
)
UPDATE public.sources AS s
   SET kind = canonical.kind,
       record = canonical.record,
       authority_profile = canonical.record -> 'eligibility',
       licence = canonical.record #>> '{legal,licence,identifier}',
       terms_url = canonical.record #>> '{legal,terms,url}',
       source_key = canonical.record ->> 'source_key',
       source_version = (canonical.record ->> 'source_version')::integer
  FROM canonical
 WHERE s.source_id = canonical.source_id;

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
        -- Identical to what `commit_claimset` writes, so a source committed by either door
        -- satisfies the other's immutability check.
        INSERT INTO public.sources(source_id, kind, authority_profile, licence, terms_url,
            source_key, source_version, record)
        VALUES ((v_item ->> 'source_id')::uuid, v_item ->> 'kind',
                COALESCE(v_item -> 'eligibility', '{}'::jsonb),
                v_item #>> '{legal,licence,identifier}',
                v_item #>> '{legal,terms,url}',
                v_item ->> 'source_key',
                (v_item ->> 'source_version')::integer, v_item)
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
