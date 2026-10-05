-- DB-002/T354: project content metadata only through a completed citation path.

CREATE OR REPLACE VIEW public.api_citation_paths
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
    fact.decision_id,
    fact.run_id,
    fact_evidence.evidence_ids AS fact_evidence_ids,
    claim.claim_id,
    decision.outcome AS disposition,
    decision.decided_at,
    claim.semantic_digest,
    claim_evidence.evidence_ids AS claim_evidence_ids,
    evidence.evidence_id,
    evidence.document_version_id,
    evidence.start_offset,
    evidence.end_offset,
    evidence.quoted_text,
    evidence.entailment ->> 'verdict' AS verdict,
    document.source_id,
    document.content_digest,
    document.blob_ref,
    document.record ->> 'published_at' AS published_at,
    document.record ->> 'published_at_unknown_reason' AS published_at_unknown_reason,
    document.fetched_at,
    source.source_key,
    source.source_version,
    source.record ->> 'name' AS source_name,
    source.record #>> '{eligibility,producer_use}' AS producer_use,
    completed.config_hash,
    completed.envelope,
    completed.world_clock_as_of,
    completed.checkpoint_verified_at,
    document.record ->> 'media_type' AS media_type,
    document.record ->> 'charset' AS charset
FROM public.fact_versions AS fact
JOIN public.decision_events AS decision
  ON decision.decision_id = fact.decision_id
 AND decision.outcome = 'accept'
 AND decision.record ->> 'run_id' = fact.run_id::text
JOIN public.claims AS claim
  ON claim.claim_id = fact.claim_id
 AND claim.run_id = fact.run_id
JOIN public.api_completed_run_envelopes AS completed ON completed.run_id = fact.run_id
JOIN LATERAL (
    SELECT pg_catalog.array_agg(link.evidence_id ORDER BY link.evidence_id) AS evidence_ids
    FROM public.fact_evidence AS link
    WHERE link.fact_id = fact.fact_id
      AND link.version_no = fact.version_no
) AS fact_evidence ON true
JOIN LATERAL (
    SELECT pg_catalog.array_agg(link.evidence_id ORDER BY link.evidence_id) AS evidence_ids
    FROM public.claim_evidence AS link
    WHERE link.claim_id = claim.claim_id
) AS claim_evidence ON true
JOIN LATERAL (
    SELECT fact_link.evidence_id
    FROM public.fact_evidence AS fact_link
    WHERE fact_link.fact_id = fact.fact_id
      AND fact_link.version_no = fact.version_no
    UNION
    SELECT claim_link.evidence_id
    FROM public.claim_evidence AS claim_link
    WHERE claim_link.claim_id = claim.claim_id
) AS evidence_link ON true
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = evidence_link.evidence_id
JOIN public.document_versions AS document
  ON document.document_version_id = evidence.document_version_id
 AND document.source_id = evidence.source_id
JOIN public.sources AS source ON source.source_id = document.source_id
WHERE fact.status = 'accepted'
  AND evidence.entailment ->> 'verdict' = 'entailed';

ALTER VIEW public.api_citation_paths OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_citation_paths FROM PUBLIC;
GRANT SELECT ON public.api_citation_paths TO nodetrust_api;
