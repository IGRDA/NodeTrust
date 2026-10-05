-- CTR-017 / CTR-020: complete, stable API projections owned by PostgreSQL.

ALTER TABLE public.fact_versions
    ADD COLUMN change_id uuid NOT NULL DEFAULT pg_catalog.gen_random_uuid();

CREATE UNIQUE INDEX fact_versions_change_identity
    ON public.fact_versions (change_id);

CREATE OR REPLACE VIEW public.api_fact_versions
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    fact.fact_id,
    fact.version_no,
    fact.subject_id,
    fact.predicate,
    fact.object_id,
    fact.qualifiers,
    fact.valid_from,
    fact.valid_to,
    fact.date_unknown_reason,
    fact.recorded_from,
    fact.recorded_to,
    fact.status,
    NULLIF(fact.record ->> 'confidence', '')::double precision AS confidence,
    COALESCE(evidence.evidence_ids, ARRAY[]::uuid[]) AS evidence_ids,
    fact.claim_id,
    fact.decision_id,
    fact.run_id,
    fact.record ->> 'change_op' AS change_op,
    fact.record ->> 'cause' AS explicit_cause,
    fact.policy_version,
    fact.extractor_version,
    fact.taxonomy_version,
    fact.change_id,
    COALESCE(evidence.independence_groups, ARRAY[]::text[]) AS independence_groups,
    NULLIF(fact.record ->> 'last_verified_at', '')::timestamp with time zone
        AS last_verified_at,
    fact.retirement_evidence_id
FROM public.fact_versions AS fact
LEFT JOIN LATERAL (
    SELECT
        pg_catalog.array_agg(link.evidence_id ORDER BY link.evidence_id) AS evidence_ids,
        pg_catalog.array_agg(DISTINCT span.independence_group ORDER BY span.independence_group)
            FILTER (WHERE span.independence_group IS NOT NULL) AS independence_groups
    FROM public.fact_evidence AS link
    JOIN public.evidence_spans AS span ON span.evidence_id = link.evidence_id
    WHERE link.fact_id = fact.fact_id
      AND link.version_no = fact.version_no
) AS evidence ON true;

ALTER VIEW public.api_fact_versions OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_fact_versions FROM PUBLIC;
GRANT SELECT ON public.api_fact_versions TO nodetrust_api;
