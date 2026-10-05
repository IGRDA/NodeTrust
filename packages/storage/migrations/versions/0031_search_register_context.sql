-- Read register context (jurisdiction, LEI) from the evidence row rather than the document.
--
-- 0029 read them from `document_versions.record`, which is correct only when a document
-- describes exactly one company. GLEIF children arrive many-to-a-page, so every child would
-- have reported its parent page's context, or null. The evidence span knows which entity it
-- names; the document does not.

DROP VIEW IF EXISTS public.api_entity_search;
-- Search: CTR-001 kind straight from `entities.type`, plus the designation flag so the rail
-- can show abstention before a node is ever added to a canvas.
CREATE VIEW public.api_entity_search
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
    COALESCE(evidence.record ->> 'jurisdiction', document.record ->> 'jurisdiction') AS jurisdiction,
    COALESCE(evidence.record ->> 'lei', document.record ->> 'lei') AS lei,
    designation.designation_status
FROM public.entity_aliases AS alias
JOIN public.entities AS entity ON entity.internal_id = alias.entity_id
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = alias.evidence_id
JOIN public.document_versions AS document ON document.document_version_id = evidence.document_version_id
JOIN public.api_entity_designation AS designation ON designation.entity_id = alias.entity_id;

ALTER VIEW public.api_entity_search OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_search FROM PUBLIC;
GRANT SELECT ON public.api_entity_search TO nodetrust_api;

