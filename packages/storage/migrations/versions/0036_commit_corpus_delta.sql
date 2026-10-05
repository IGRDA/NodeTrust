-- The corpus delta door: supersede and retire what a re-fetched register document changed.
--
-- `commit_corpus_batch` (0028/0030/0035) is a seeding door — every fact it writes is version 1
-- of a new belief. Turning a static snapshot into a corpus that can say *what changed today*
-- needs the other two operations of GLO-034, and they carry different evidence bars:
--
--   MAINTAIN  the register still says it. No new version. Not expressed here at all.
--   SUPERSEDE the register still publishes this (subject, predicate, object) but with
--             different attributes, or we now read the same bytes differently. The prior
--             belief period closes and a new one opens; `extractor_version` on each version is
--             what lets a reader tell "the source changed" from "our interpretation changed"
--             (DOM-003).
--   RETIRE    the register no longer publishes it. DOM-002 sets `retirement_bar` to
--             `positive_evidence_only` for every predicate in the registry, and DOM-003 is
--             blunt that absence is never evidence of ending.
--
-- The retirement guard below is the load-bearing part of this migration. It refuses any
-- retirement whose evidence span does not resolve to a *newly retained version of the very
-- document that carried the prior fact*. A fetch that failed retains no document version, so
-- it can produce no qualifying evidence, so it cannot retire anything — the bad state is
-- unreachable rather than merely untested. An absence we cannot justify that way is written to
-- `absence_observations` (BEH-005) and the fact stays accepted, which is what DOM-003 asks for.

CREATE OR REPLACE FUNCTION public.commit_corpus_delta(batch jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_item jsonb;
    v_prior public.fact_versions%ROWTYPE;
    v_recorded_from timestamp with time zone;
    v_delta_key text;
    v_evidence_id uuid;
    v_document_id uuid;
    v_new_version integer;
    v_superseded integer := 0;
    v_retired integer := 0;
    v_observed integer := 0;
    v_skipped integer := 0;
BEGIN
    IF pg_catalog.jsonb_typeof(batch) <> 'object' THEN
        RAISE EXCEPTION 'corpus delta batch must be an object' USING ERRCODE = '23514';
    END IF;
    v_recorded_from := (batch ->> 'recorded_from')::timestamp with time zone;
    IF v_recorded_from IS NULL THEN
        RAISE EXCEPTION 'corpus delta batch must declare recorded_from' USING ERRCODE = '23514';
    END IF;

    -- Observations of absence first: a retirement that is refused below still leaves the
    -- observation behind, which is the auditable record that we looked and did not find.
    FOR v_item IN SELECT value
                    FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'absence', '[]'::jsonb))
    LOOP
        INSERT INTO public.absence_observations(observation_id, prior_fact_id, entity_id,
            predicate, observed_at, source_id, document_version_id, coverage, note,
            follow_up_task_id)
        VALUES ((v_item ->> 'observation_id')::uuid, (v_item ->> 'prior_fact_id')::uuid,
                (v_item ->> 'entity_id')::uuid, v_item ->> 'predicate',
                COALESCE((v_item ->> 'observed_at')::timestamp with time zone, v_recorded_from),
                (v_item ->> 'source_id')::uuid, (v_item ->> 'document_version_id')::uuid,
                v_item ->> 'coverage', v_item ->> 'note', NULL)
        ON CONFLICT (observation_id) DO NOTHING;
        GET DIAGNOSTICS v_new_version = ROW_COUNT;
        v_observed := v_observed + v_new_version;
    END LOOP;

    FOR v_item IN SELECT value
                    FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'supersede', '[]'::jsonb))
    LOOP
        v_delta_key := v_item ->> 'delta_key';
        IF v_delta_key IS NULL OR pg_catalog.btrim(v_delta_key) = '' THEN
            RAISE EXCEPTION 'a superseding delta entry must carry a delta_key'
                USING ERRCODE = '23514';
        END IF;
        -- Idempotence is decided before the insert, because the belief-closing trigger fires
        -- BEFORE INSERT: an `ON CONFLICT DO NOTHING` would already have closed the prior
        -- version's belief period by the time the conflict was detected.
        IF EXISTS (
            SELECT 1 FROM public.fact_versions
            WHERE fact_id = (v_item ->> 'fact_id')::uuid
              AND record ->> 'delta_key' = v_delta_key
        ) THEN
            v_skipped := v_skipped + 1;
            CONTINUE;
        END IF;

        SELECT * INTO v_prior
        FROM public.fact_versions
        WHERE fact_id = (v_item ->> 'fact_id')::uuid
          AND recorded_to IS NULL
          AND status = 'accepted'
        ORDER BY version_no DESC
        LIMIT 1
        FOR UPDATE;
        IF NOT FOUND THEN
            v_skipped := v_skipped + 1;
            CONTINUE;
        END IF;

        v_new_version := v_prior.version_no + 1;
        INSERT INTO public.fact_versions(fact_id, version_no, subject_id, predicate, object_id,
            qualifiers, valid_from, valid_to, date_unknown_reason, recorded_from, recorded_to,
            status, percentage, percentage_unknown_reason, currency, retirement_evidence_id,
            policy_version, extractor_version, taxonomy_version, run_id,
            semantic_artifact_digest, semantic_claim_key, claim_id, decision_id, record)
        VALUES (v_prior.fact_id, v_new_version, v_prior.subject_id, v_prior.predicate,
                v_prior.object_id, COALESCE(v_item -> 'qualifiers', v_prior.qualifiers),
                (v_item ->> 'valid_from')::date, NULL,
                CASE WHEN v_item ->> 'valid_from' IS NULL
                     THEN COALESCE(v_item ->> 'date_unknown_reason', v_prior.date_unknown_reason,
                                   'The register did not publish an effective date.')
                     ELSE NULL END,
                v_recorded_from, NULL, 'accepted',
                (v_item ->> 'percentage')::numeric,
                CASE WHEN v_item ->> 'percentage' IS NULL
                     THEN COALESCE(v_item ->> 'percentage_unknown_reason',
                                   v_prior.percentage_unknown_reason,
                                   'This relationship does not express an ownership share.')
                     ELSE NULL END,
                NULL, NULL,
                COALESCE(v_item ->> 'policy_version', v_prior.policy_version),
                COALESCE(v_item ->> 'extractor_version', v_prior.extractor_version),
                v_prior.taxonomy_version, v_prior.run_id,
                v_delta_key, v_prior.fact_id::text, v_prior.claim_id, v_prior.decision_id,
                pg_catalog.jsonb_build_object(
                    'change_op', 'supersede',
                    'delta_key', v_delta_key,
                    'cause', COALESCE(v_item ->> 'cause', 'effective'),
                    'corpus_delta', v_item));
        INSERT INTO public.fact_evidence(fact_id, version_no, evidence_id)
        VALUES (v_prior.fact_id, v_new_version, (v_item ->> 'evidence_id')::uuid)
        ON CONFLICT DO NOTHING;
        INSERT INTO public.outbox_events(aggregate_type, aggregate_id, event_type, payload,
            occurred_at)
        VALUES ('fact', v_prior.fact_id, 'fact.superseded',
                pg_catalog.jsonb_build_object('fact_id', v_prior.fact_id, 'version_no',
                                              v_new_version, 'cause',
                                              COALESCE(v_item ->> 'cause', 'effective')),
                v_recorded_from);
        v_superseded := v_superseded + 1;
    END LOOP;

    FOR v_item IN SELECT value
                    FROM pg_catalog.jsonb_array_elements(COALESCE(batch -> 'retire', '[]'::jsonb))
    LOOP
        v_evidence_id := (v_item ->> 'evidence_id')::uuid;
        SELECT * INTO v_prior
        FROM public.fact_versions
        WHERE fact_id = (v_item ->> 'fact_id')::uuid
          AND recorded_to IS NULL
        ORDER BY version_no DESC
        LIMIT 1
        FOR UPDATE;
        IF NOT FOUND OR v_prior.status = 'retired' THEN
            -- Already retired, or never believed. Retiring twice is a no-op, not an error.
            v_skipped := v_skipped + 1;
            CONTINUE;
        END IF;

        SELECT document_version.document_id INTO v_document_id
        FROM public.evidence_spans AS span
        JOIN public.document_versions AS document_version
          ON document_version.document_version_id = span.document_version_id
        WHERE span.evidence_id = v_evidence_id;
        IF v_document_id IS NULL THEN
            RAISE EXCEPTION 'corpus retirement evidence % is not a retained span', v_evidence_id
                USING ERRCODE = '23503';
        END IF;

        -- The whole guard. The retirement must be evidenced by a retained version of the same
        -- document that carried the prior belief, and by a *different* version of it: the
        -- register republished the record without the relationship. A failed fetch retains no
        -- new version, so it can never reach this branch.
        IF NOT EXISTS (
            SELECT 1
            FROM public.fact_evidence AS link
            JOIN public.evidence_spans AS span ON span.evidence_id = link.evidence_id
            JOIN public.document_versions AS prior_version
              ON prior_version.document_version_id = span.document_version_id
            WHERE link.fact_id = v_prior.fact_id
              AND prior_version.document_id = v_document_id
              AND prior_version.document_version_id <> (
                    SELECT document_version_id FROM public.evidence_spans
                    WHERE evidence_id = v_evidence_id)
        ) THEN
            RAISE EXCEPTION
                'corpus retirement of fact % requires positive evidence from a newly retained '
                'version of the document that carried it', v_prior.fact_id
                USING ERRCODE = '23514';
        END IF;

        PERFORM public.retire_fact(
            v_prior.fact_id,
            pg_catalog.jsonb_build_object(
                'kind', COALESCE(v_item ->> 'kind', 'register_record_replacement'),
                'evidence_id', v_evidence_id,
                'observed_at', v_recorded_from,
                'cause', COALESCE(v_item ->> 'cause', 'effective'),
                'coverage', v_item ->> 'coverage',
                'note', v_item ->> 'note'));
        v_retired := v_retired + 1;
    END LOOP;

    RETURN pg_catalog.jsonb_build_object(
        'status', 'committed',
        'superseded', v_superseded,
        'retired', v_retired,
        'absence_observations', v_observed,
        'skipped', v_skipped);
END
$function$;

ALTER FUNCTION public.commit_corpus_delta(jsonb) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.commit_corpus_delta(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.commit_corpus_delta(jsonb) TO nodetrust_committer;
