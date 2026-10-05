-- CTR-036/037 at 1.1.0 and CTR-038: the read models the workspace is served from.
--
-- ADR-0064: the neighbourhood joins the predicate registry, so an edge cannot be served
-- without the label it will be drawn with, and no client has to invent one.

CREATE OR REPLACE VIEW public.api_entity_designation
WITH (security_barrier = true, security_invoker = false)
AS
SELECT entity.internal_id AS entity_id,
       CASE WHEN bool_or(fact.predicate = 'DESIGNATED_BY') THEN 'designated' ELSE 'none' END
           AS designation_status
FROM public.entities AS entity
LEFT JOIN public.fact_versions AS fact
       ON fact.subject_id = entity.internal_id
      AND fact.status = 'accepted'
      AND fact.predicate = 'DESIGNATED_BY'
GROUP BY entity.internal_id;

ALTER VIEW public.api_entity_designation OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_designation FROM PUBLIC;
GRANT SELECT ON public.api_entity_designation TO nodetrust_api;

-- Search: CTR-001 kind straight from `entities.type`, plus the designation flag so the rail
-- can show abstention before a node is ever added to a canvas.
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
    COALESCE(document.record ->> 'jurisdiction', document.record ->> 'country') AS jurisdiction,
    document.record ->> 'lei' AS lei,
    designation.designation_status
FROM public.entity_aliases AS alias
JOIN public.entities AS entity ON entity.internal_id = alias.entity_id
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = alias.evidence_id
JOIN public.document_versions AS document ON document.document_version_id = evidence.document_version_id
JOIN public.api_entity_designation AS designation ON designation.entity_id = alias.entity_id;

ALTER VIEW public.api_entity_search OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_search FROM PUBLIC;
GRANT SELECT ON public.api_entity_search TO nodetrust_api;

-- Neighbourhood: every edge carries its registry label, category and direction verb.
-- The join is INNER on purpose — an unregistered predicate must not reach a user.
-- Dropped rather than replaced: CREATE OR REPLACE cannot insert columns mid-list.
DROP VIEW IF EXISTS public.api_entity_neighborhood;
CREATE VIEW public.api_entity_neighborhood
WITH (security_barrier = true, security_invoker = false)
AS
SELECT fact.fact_id, fact.version_no, fact.subject_id, fact.object_id, fact.predicate,
       registry.display_label AS predicate_label,
       registry.category AS predicate_category,
       registry.direction_verb,
       fact.valid_from, fact.valid_to, fact.status, fact.percentage, fact.percentage_unknown_reason,
       fact.qualifiers,
       evidence.evidence_ids
FROM public.fact_versions AS fact
JOIN public.predicate_registry AS registry ON registry.predicate_id = fact.predicate
JOIN LATERAL (
    SELECT array_agg(link.evidence_id ORDER BY link.evidence_id) AS evidence_ids
    FROM public.fact_evidence AS link
    WHERE link.fact_id = fact.fact_id AND link.version_no = fact.version_no
) AS evidence ON true
WHERE fact.status = 'accepted' AND evidence.evidence_ids IS NOT NULL;

ALTER VIEW public.api_entity_neighborhood OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_neighborhood FROM PUBLIC;
GRANT SELECT ON public.api_entity_neighborhood TO nodetrust_api;

-- CTR-038: the inspector's Properties panel reads the retained register record, and every row
-- carries the evidence that supports it.
CREATE OR REPLACE VIEW public.api_entity_properties
WITH (security_barrier = true, security_invoker = false)
AS
SELECT alias.entity_id,
       'names'::text AS property_group,
       alias.alias_type AS property_key,
       alias.text AS property_value,
       alias.script,
       alias.language,
       alias.valid_from,
       alias.valid_to,
       alias.evidence_id
FROM public.entity_aliases AS alias;

ALTER VIEW public.api_entity_properties OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_properties FROM PUBLIC;
GRANT SELECT ON public.api_entity_properties TO nodetrust_api;

CREATE INDEX IF NOT EXISTS entity_aliases_text_lower_index
    ON public.entity_aliases (lower(text));
