-- CTR-036/037: expose only evidence-backed register metadata through API views.

CREATE OR REPLACE VIEW public.api_entity_search
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    alias.entity_id,
    alias.text AS alias_text,
    alias.alias_type,
    alias.script,
    alias.language,
    alias.valid_from,
    alias.valid_to,
    alias.evidence_id,
    entity.type AS entity_type,
    entity.identity_state,
    document.record ->> 'jurisdiction' AS jurisdiction,
    document.record ->> 'lei' AS lei
FROM public.entity_aliases AS alias
JOIN public.entities AS entity ON entity.internal_id = alias.entity_id
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = alias.evidence_id
JOIN public.document_versions AS document ON document.document_version_id = evidence.document_version_id;

ALTER VIEW public.api_entity_search OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_search FROM PUBLIC;
GRANT SELECT ON public.api_entity_search TO nodetrust_api;

CREATE OR REPLACE VIEW public.api_graph_evidence
WITH (security_barrier = true, security_invoker = false)
AS
SELECT evidence.evidence_id, evidence.start_offset, evidence.end_offset, evidence.quoted_text,
       evidence.document_version_id, source_document.url AS source_url, source.source_id,
       source.kind AS source_kind, source.terms_url
FROM public.evidence_spans AS evidence
JOIN public.document_versions AS document ON document.document_version_id = evidence.document_version_id
JOIN public.documents AS source_document ON source_document.document_id = document.document_id
JOIN public.sources AS source ON source.source_id = evidence.source_id;

ALTER VIEW public.api_graph_evidence OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_graph_evidence FROM PUBLIC;
GRANT SELECT ON public.api_graph_evidence TO nodetrust_api;
