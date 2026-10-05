-- CTR-037: graph traversal is derived from accepted PostgreSQL facts, never persisted separately.

CREATE INDEX IF NOT EXISTS fact_versions_subject_id_index ON public.fact_versions(subject_id);
CREATE INDEX IF NOT EXISTS fact_versions_object_id_index ON public.fact_versions(object_id);

CREATE OR REPLACE VIEW public.api_entity_neighborhood
WITH (security_barrier = true, security_invoker = false)
AS
SELECT fact.fact_id, fact.version_no, fact.subject_id, fact.object_id, fact.predicate,
       fact.valid_from, fact.valid_to, fact.status, fact.percentage, fact.percentage_unknown_reason,
       evidence.evidence_ids
FROM public.fact_versions AS fact
JOIN LATERAL (
    SELECT array_agg(link.evidence_id ORDER BY link.evidence_id) AS evidence_ids
    FROM public.fact_evidence AS link
    WHERE link.fact_id = fact.fact_id AND link.version_no = fact.version_no
) AS evidence ON true
WHERE fact.status = 'accepted';

ALTER VIEW public.api_entity_neighborhood OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_neighborhood FROM PUBLIC;
GRANT SELECT ON public.api_entity_neighborhood TO nodetrust_api;
