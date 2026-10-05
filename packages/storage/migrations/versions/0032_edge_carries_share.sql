-- CTR-037: say whether a predicate expresses an ownership share at all.
--
-- Without it a client cannot tell "the share is unknown" from "a share is not a thing this
-- relationship has", and renders "Registered as · unknown %" against a company number.

DROP VIEW IF EXISTS public.api_entity_neighborhood;
CREATE VIEW public.api_entity_neighborhood
WITH (security_barrier = true, security_invoker = false)
AS
SELECT fact.fact_id, fact.version_no, fact.subject_id, fact.object_id, fact.predicate,
       registry.display_label AS predicate_label,
       registry.category AS predicate_category,
       registry.direction_verb,
       ('percentage_unknown_reason' = ANY (registry.required_qualifiers)) AS carries_share,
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

-- A registration identifier is not an ownership share; it was inheriting one only because it
-- shares a DOM-002 category with relations that are.
UPDATE public.predicate_registry SET required_qualifiers = '{}'
WHERE predicate_id IN ('REGISTERED_AS', 'SUCCEEDED_BY');
