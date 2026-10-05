-- CTR-012 ReviewCase (Slice 1 / DOM-002): accepted since `001`, never given a table.
--
-- DOM-002 says a vague relation's "correct output is a ReviewCase, not a vague edge". Before
-- this migration nothing could produce one: the sanctions join, the OFAC relation-vocabulary
-- exclusion, and every other abstention this system computes were discarded rather than
-- surfaced. This gives the contract a table, a SECURITY DEFINER write door restricted to the
-- Committer, and a read projection for the API role — the same shape every other accepted
-- record in this schema already has.
--
-- The table carries one column CTR-012 does not: `metadata`. The wire contract is deliberately
-- generic (`subject_refs`/`candidate_refs`/`evidence_ids`/`reason`) so it can host every case
-- type DOM-002 names, but CTR-038's `unresolved_candidate` projection needs a human label and
-- an authority to render — exactly the shape `nodetrust_resolution.sanctions.UnresolvedCandidate`
-- already produces. Storing it here, rather than re-deriving it unreliably from `reason` prose
-- at read time, is the same choice `fact_versions.record` and `evidence_spans.entailment` already
-- made: the public contract stays closed: this is internal projection fuel, not a schema field.

CREATE TABLE public.review_cases (
    review_case_id uuid PRIMARY KEY,
    schema_version text NOT NULL CHECK (schema_version = '1.0.0'),
    case_type text NOT NULL
        CHECK (case_type IN ('ambiguous_identity', 'conflicting_claim', 'absence_observation')),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    subject_refs uuid[] NOT NULL CHECK (pg_catalog.cardinality(subject_refs) >= 1),
    candidate_refs uuid[] NOT NULL CHECK (pg_catalog.cardinality(candidate_refs) >= 1),
    evidence_ids uuid[] NOT NULL CHECK (pg_catalog.cardinality(evidence_ids) >= 1),
    reason text NOT NULL CHECK (reason ~ '\S'),
    created_at timestamp with time zone NOT NULL,
    run_id uuid NOT NULL,
    resolution_ref uuid,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (pg_catalog.jsonb_typeof(metadata) = 'object')
);

-- Every ref must resolve, or the case cites something that was never retained.
CREATE OR REPLACE FUNCTION public.reject_review_case_dangling_refs()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.unnest(NEW.subject_refs || NEW.candidate_refs) AS ref
        WHERE NOT EXISTS (SELECT 1 FROM public.entities WHERE internal_id = ref)
    ) THEN
        RAISE EXCEPTION 'review case names an entity that was never retained' USING ERRCODE = '23503';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.unnest(NEW.evidence_ids) AS ref
        WHERE NOT EXISTS (SELECT 1 FROM public.evidence_spans WHERE evidence_id = ref)
    ) THEN
        RAISE EXCEPTION 'review case cites evidence that was never retained' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END
$function$;

CREATE CONSTRAINT TRIGGER review_cases_require_retained_refs
    AFTER INSERT OR UPDATE ON public.review_cases
    DEFERRABLE INITIALLY IMMEDIATE
    FOR EACH ROW
    EXECUTE FUNCTION public.reject_review_case_dangling_refs();

CREATE OR REPLACE FUNCTION public.commit_review_cases(batch jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_item jsonb;
    v_rows integer;
    v_inserted integer := 0;
    v_skipped integer := 0;
BEGIN
    FOR v_item IN SELECT value FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'cases', '[]'::jsonb))
    LOOP
        IF v_item ?| ARRAY['unexpected']
           OR NOT (v_item ?& ARRAY[
                'review_case_id', 'schema_version', 'case_type', 'status', 'subject_refs',
                'candidate_refs', 'evidence_ids', 'reason', 'created_at', 'run_id'
           ]) THEN
            RAISE EXCEPTION 'review case is missing a required CTR-012 field' USING ERRCODE = '23514';
        END IF;

        INSERT INTO public.review_cases(
            review_case_id, schema_version, case_type, status, subject_refs, candidate_refs,
            evidence_ids, reason, created_at, run_id, resolution_ref, metadata
        )
        VALUES (
            (v_item ->> 'review_case_id')::uuid,
            v_item ->> 'schema_version',
            v_item ->> 'case_type',
            v_item ->> 'status',
            (SELECT pg_catalog.array_agg(value::text::uuid)
               FROM pg_catalog.jsonb_array_elements_text(v_item -> 'subject_refs')),
            (SELECT pg_catalog.array_agg(value::text::uuid)
               FROM pg_catalog.jsonb_array_elements_text(v_item -> 'candidate_refs')),
            (SELECT pg_catalog.array_agg(value::text::uuid)
               FROM pg_catalog.jsonb_array_elements_text(v_item -> 'evidence_ids')),
            v_item ->> 'reason',
            (v_item ->> 'created_at')::timestamptz,
            (v_item ->> 'run_id')::uuid,
            NULLIF(v_item ->> 'resolution_ref', '')::uuid,
            COALESCE(v_item -> 'metadata', '{}'::jsonb)
        )
        ON CONFLICT (review_case_id) DO NOTHING;

        GET DIAGNOSTICS v_rows = ROW_COUNT;
        IF v_rows = 1 THEN
            v_inserted := v_inserted + 1;
        ELSE
            v_skipped := v_skipped + 1;
        END IF;
    END LOOP;

    RETURN pg_catalog.jsonb_build_object('inserted', v_inserted, 'skipped', v_skipped);
END
$function$;

ALTER TABLE public.review_cases OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION public.commit_review_cases(jsonb) OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION public.reject_review_case_dangling_refs() OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON TABLE public.review_cases FROM PUBLIC;
REVOKE ALL ON FUNCTION public.commit_review_cases(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.commit_review_cases(jsonb) TO nodetrust_committer;

-- CTR-038's `unresolved_candidate` shape, straight off the metadata this door already stored.
CREATE VIEW public.api_review_cases
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    review_case_id, case_type, status, subject_refs, candidate_refs, evidence_ids, reason,
    created_at, run_id, resolution_ref, metadata
FROM public.review_cases;

ALTER VIEW public.api_review_cases OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_review_cases FROM PUBLIC;
GRANT SELECT ON public.api_review_cases TO nodetrust_api;

-- Gate 12 (corpus verify) and the search rail both need a candidate to read as something other
-- than silence. `designated` stays authoritative over `unresolved_candidate`: an entity that is
-- both is not ambiguous, it is confirmed.
CREATE OR REPLACE VIEW public.api_entity_designation
WITH (security_barrier = true, security_invoker = false)
AS
SELECT entity.internal_id AS entity_id,
       CASE
           WHEN bool_or(fact.predicate = 'DESIGNATED_BY') THEN 'designated'
           WHEN bool_or(review.review_case_id IS NOT NULL) THEN 'unresolved_candidate'
           ELSE 'none'
       END AS designation_status
FROM public.entities AS entity
LEFT JOIN public.fact_versions AS fact
       ON fact.subject_id = entity.internal_id
      AND fact.status = 'accepted'
      AND fact.predicate = 'DESIGNATED_BY'
LEFT JOIN public.review_cases AS review
       ON review.case_type = 'ambiguous_identity'
      AND review.status = 'open'
      AND entity.internal_id = ANY(review.candidate_refs)
GROUP BY entity.internal_id;

ALTER VIEW public.api_entity_designation OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_designation FROM PUBLIC;
GRANT SELECT ON public.api_entity_designation TO nodetrust_api;
