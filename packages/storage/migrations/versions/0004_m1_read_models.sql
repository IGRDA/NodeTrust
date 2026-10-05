-- BEH-020 / BEH-023 / INV-070: least-privilege M1 read and projection surfaces.

CREATE OR REPLACE VIEW public.planner_run_status
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    run_id,
    status,
    started_at,
    completed_at,
    state ->> 'state' AS run_state,
    COALESCE(
        NULLIF(state ->> 'checkpoint_id', ''),
        NULLIF(state #>> '{checkpoint_verification,checkpoint_id}', '')
    )::uuid AS checkpoint_id,
    COALESCE(
        state ->> 'verification_state',
        state #>> '{checkpoint_verification,verification_state}'
    ) AS verification_state,
    config_hash
FROM public.research_runs;

ALTER VIEW public.planner_run_status OWNER TO nodetrust_planner_view_owner;
REVOKE ALL ON public.planner_run_status FROM PUBLIC;
GRANT SELECT ON public.planner_run_status TO nodetrust_planner;

CREATE VIEW public.api_run_status
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    run_id,
    status,
    started_at,
    completed_at,
    state ->> 'state' AS run_state,
    COALESCE(
        NULLIF(state ->> 'checkpoint_id', ''),
        NULLIF(state #>> '{checkpoint_verification,checkpoint_id}', '')
    )::uuid AS checkpoint_id,
    COALESCE(
        state ->> 'verification_state',
        state #>> '{checkpoint_verification,verification_state}'
    ) AS verification_state,
    config_hash
FROM public.research_runs;

CREATE VIEW public.api_fact_versions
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
    fact.taxonomy_version
FROM public.fact_versions AS fact
LEFT JOIN LATERAL (
    SELECT pg_catalog.array_agg(link.evidence_id ORDER BY link.evidence_id) AS evidence_ids
    FROM public.fact_evidence AS link
    WHERE link.fact_id = fact.fact_id
      AND link.version_no = fact.version_no
) AS evidence ON true;

CREATE VIEW public.api_citation_paths
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    fact.fact_id,
    fact.version_no,
    fact.decision_id,
    fact.run_id,
    COALESCE(fact_evidence.evidence_ids, ARRAY[]::uuid[]) AS fact_evidence_ids,
    claim.claim_id,
    decision.outcome AS disposition,
    claim.semantic_digest,
    COALESCE(claim_evidence.evidence_ids, ARRAY[]::uuid[]) AS claim_evidence_ids,
    evidence.evidence_id,
    evidence.document_version_id,
    evidence.start_offset,
    evidence.end_offset,
    evidence.quoted_text,
    evidence.entailment ->> 'verdict' AS verdict,
    document.source_id,
    document.content_digest,
    document.blob_ref,
    document.fetched_at,
    source.source_key,
    source.source_version,
    source.record #>> '{eligibility,producer_use}' AS producer_use,
    run.config_hash,
    run.state ->> 'state' AS run_state
FROM public.fact_versions AS fact
JOIN public.decision_events AS decision
  ON decision.decision_id = fact.decision_id
 AND decision.outcome = 'accept'
 AND decision.record ->> 'run_id' = fact.run_id::text
JOIN public.claims AS claim
  ON claim.claim_id = fact.claim_id
 AND claim.run_id = fact.run_id
JOIN public.fact_evidence AS fact_link
  ON fact_link.fact_id = fact.fact_id
 AND fact_link.version_no = fact.version_no
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = fact_link.evidence_id
JOIN public.document_versions AS document
  ON document.document_version_id = evidence.document_version_id
 AND document.source_id = evidence.source_id
JOIN public.sources AS source ON source.source_id = document.source_id
JOIN public.research_runs AS run ON run.run_id = fact.run_id
LEFT JOIN LATERAL (
    SELECT pg_catalog.array_agg(link.evidence_id ORDER BY link.evidence_id) AS evidence_ids
    FROM public.fact_evidence AS link
    WHERE link.fact_id = fact.fact_id
      AND link.version_no = fact.version_no
) AS fact_evidence ON true
LEFT JOIN LATERAL (
    SELECT pg_catalog.array_agg(link.evidence_id ORDER BY link.evidence_id) AS evidence_ids
    FROM public.claim_evidence AS link
    WHERE link.claim_id = claim.claim_id
) AS claim_evidence ON true
WHERE fact.record ->> 'status' = 'accepted'
  AND evidence.entailment ->> 'verdict' = 'entailed';

CREATE VIEW public.api_entity_source_coverage
WITH (security_barrier = true, security_invoker = false)
AS
SELECT DISTINCT
    (claim.subject_ref ->> 'entity_id')::uuid AS entity_id,
    evidence.source_id
FROM public.claims AS claim
JOIN public.claim_evidence AS link ON link.claim_id = claim.claim_id
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = link.evidence_id
WHERE claim.subject_ref ->> 'kind' = 'resolved'
  AND NULLIF(claim.subject_ref ->> 'entity_id', '') IS NOT NULL;

CREATE VIEW public.api_eligible_sources
WITH (security_barrier = true, security_invoker = false)
AS
SELECT source_id
FROM public.sources
WHERE record #>> '{eligibility,producer_use}' = 'evidence'
  AND record #>> '{status,state}' = 'active';

CREATE VIEW public.api_entity_run_coverage
WITH (security_barrier = true, security_invoker = false)
AS
SELECT DISTINCT
    (claim.subject_ref ->> 'entity_id')::uuid AS entity_id,
    run.run_id,
    COALESCE(run.envelope #> '{coverage,open_questions}', '[]'::jsonb) AS open_questions
FROM public.claims AS claim
JOIN public.research_runs AS run ON run.run_id = claim.run_id
WHERE claim.subject_ref ->> 'kind' = 'resolved'
  AND NULLIF(claim.subject_ref ->> 'entity_id', '') IS NOT NULL;

ALTER VIEW public.api_run_status OWNER TO nodetrust_commit_function_owner;
ALTER VIEW public.api_fact_versions OWNER TO nodetrust_commit_function_owner;
ALTER VIEW public.api_citation_paths OWNER TO nodetrust_commit_function_owner;
ALTER VIEW public.api_entity_source_coverage OWNER TO nodetrust_commit_function_owner;
ALTER VIEW public.api_eligible_sources OWNER TO nodetrust_commit_function_owner;
ALTER VIEW public.api_entity_run_coverage OWNER TO nodetrust_commit_function_owner;

REVOKE ALL ON public.api_run_status, public.api_fact_versions,
    public.api_citation_paths, public.api_entity_source_coverage,
    public.api_eligible_sources, public.api_entity_run_coverage FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO nodetrust_api;
GRANT SELECT ON public.api_run_status, public.api_fact_versions,
    public.api_citation_paths, public.api_entity_source_coverage,
    public.api_eligible_sources, public.api_entity_run_coverage TO nodetrust_api;
