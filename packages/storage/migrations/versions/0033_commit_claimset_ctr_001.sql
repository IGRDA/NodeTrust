-- CTR-001 / FR-109: the claim-commit door writes a contract-legal entity kind.
--
-- 0027 closed `entities.type` and reissued the GLEIF door, but `commit_claimset` — the main
-- write path from 0002 — still wrote 'organization' and therefore could no longer insert an
-- entity at all. Reissued verbatim apart from the two entity-kind literals.

CREATE OR REPLACE FUNCTION public.commit_claimset(commit_batch jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_signed jsonb;
    v_payload jsonb;
    v_run jsonb;
    v_claim jsonb;
    v_decision jsonb;
    v_fact jsonb;
    v_proposal jsonb;
    v_judged jsonb;
    v_document jsonb;
    v_source jsonb;
    v_task jsonb;
    v_count integer;
    v_run_id uuid;
    v_config_hash text;
    v_semantic_artifact_digest text;
    v_claim_semantic_key text;
    v_decision_id uuid;
    v_recorded_from timestamp with time zone;
    v_result jsonb;
    v_semantic_claim_keys jsonb;
BEGIN
    IF pg_catalog.jsonb_typeof(commit_batch) <> 'object'
       OR NOT commit_batch ?& ARRAY[
           'signed_claimset', 'source_records', 'document_versions', 'judged_evidence',
           'decision_events', 'fact_projections', 'follow_up_tasks', 'run_state'
       ]
       OR (SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(commit_batch)) <> 8
    THEN
        RAISE EXCEPTION 'CommitBatch is not the closed DB-002 boundary'
            USING ERRCODE = '23514';
    END IF;

    FOREACH v_claim_semantic_key IN ARRAY ARRAY[
        'source_records', 'document_versions', 'judged_evidence', 'decision_events',
        'fact_projections', 'follow_up_tasks'
    ]
    LOOP
        IF pg_catalog.jsonb_typeof(commit_batch -> v_claim_semantic_key) <> 'array' THEN
            RAISE EXCEPTION 'CommitBatch component % must be an array', v_claim_semantic_key
                USING ERRCODE = '23514';
        END IF;
    END LOOP;

    v_signed := commit_batch -> 'signed_claimset';
    v_payload := v_signed -> 'payload';
    v_run := commit_batch -> 'run_state';
    IF pg_catalog.jsonb_typeof(v_signed) <> 'object'
       OR pg_catalog.jsonb_typeof(v_payload) <> 'object'
       OR pg_catalog.jsonb_typeof(v_run) <> 'object'
       OR pg_catalog.jsonb_typeof(v_payload -> 'claims') <> 'array'
       OR pg_catalog.jsonb_typeof(v_payload -> 'evidence') <> 'array'
       OR pg_catalog.jsonb_typeof(v_payload -> 'document_versions') <> 'array'
    THEN
        RAISE EXCEPTION 'signed ClaimSet or RunEnvelope is malformed'
            USING ERRCODE = '23514';
    END IF;

    v_run_id := (v_run ->> 'run_id')::uuid;
    v_config_hash := v_run ->> 'config_hash';
    v_semantic_artifact_digest := v_run #>> '{semantic_projection,semantic_digest}';
    v_recorded_from := (v_run ->> 'recorded_from')::timestamp with time zone;
    IF v_payload ->> 'run_id' IS DISTINCT FROM v_run ->> 'run_id'
       OR v_signed #>> '{envelope,protected,run_id}' IS DISTINCT FROM v_run ->> 'run_id'
       OR v_payload ->> 'claimset_id'
            IS DISTINCT FROM v_signed #>> '{envelope,protected,claimset_id}'
       OR v_payload ->> 'producer_config_hash' IS DISTINCT FROM v_config_hash
       OR v_semantic_artifact_digest IS NULL
       OR v_semantic_artifact_digest !~ '^[0-9a-f]{64}$'
       OR v_run #>> '{state,state}' <> 'checkpointing'
    THEN
        RAISE EXCEPTION 'run/config/ClaimSet lineage is inconsistent'
            USING ERRCODE = '23514';
    END IF;

    SELECT pg_catalog.count(*) INTO v_count
    FROM pg_catalog.jsonb_array_elements(v_payload -> 'evidence');
    IF v_count <> (
        SELECT pg_catalog.count(*)
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'judged_evidence')
    ) THEN
        RAISE EXCEPTION 'signed proposal and judged evidence bijection count differs'
            USING ERRCODE = '23514';
    END IF;

    FOR v_proposal IN
        SELECT value FROM pg_catalog.jsonb_array_elements(v_payload -> 'evidence')
    LOOP
        SELECT pg_catalog.count(*), pg_catalog.min(value::text)::jsonb
          INTO v_count, v_judged
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'judged_evidence')
        WHERE value ->> 'evidence_id' = v_proposal ->> 'evidence_id';
        IF v_count <> 1 THEN
            RAISE EXCEPTION 'evidence duplicate or missing violates proposal/judged bijection'
                USING ERRCODE = '23514';
        END IF;
        IF v_judged ->> 'document_version_id'
                IS DISTINCT FROM v_proposal ->> 'document_version_id'
           OR v_judged -> 'start_offset' IS DISTINCT FROM v_proposal -> 'start_offset'
           OR v_judged -> 'end_offset' IS DISTINCT FROM v_proposal -> 'end_offset'
           OR v_judged ->> 'quoted_text' IS DISTINCT FROM v_proposal ->> 'quoted_text'
        THEN
            RAISE EXCEPTION 'judged evidence span identity/document lineage differs from proposal'
                USING ERRCODE = '23514';
        END IF;

        SELECT pg_catalog.count(*), pg_catalog.min(value::text)::jsonb
          INTO v_count, v_document
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'document_versions')
        WHERE value ->> 'document_version_id' = v_proposal ->> 'document_version_id';
        IF v_count <> 1
           OR v_document ->> 'source_id' IS DISTINCT FROM v_proposal ->> 'source_id'
        THEN
            RAISE EXCEPTION 'evidence document/source lineage is missing or inconsistent'
                USING ERRCODE = '23514';
        END IF;

        SELECT pg_catalog.count(*) INTO v_count
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'source_records')
        WHERE value ->> 'source_id' = v_proposal ->> 'source_id';
        IF v_count <> 1 THEN
            RAISE EXCEPTION 'source lineage is missing or duplicated'
                USING ERRCODE = '23514';
        END IF;
    END LOOP;

    IF EXISTS (
        SELECT 1
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'judged_evidence') AS judged
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_catalog.jsonb_array_elements(v_payload -> 'evidence') AS proposal
            WHERE proposal.value ->> 'evidence_id' = judged.value ->> 'evidence_id'
        )
    ) THEN
        RAISE EXCEPTION 'additional judged evidence violates bijection'
            USING ERRCODE = '23514';
    END IF;

    FOR v_document IN
        SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> 'document_versions')
    LOOP
        SELECT pg_catalog.count(*) INTO v_count
        FROM pg_catalog.jsonb_array_elements(v_payload -> 'document_versions')
        WHERE value ->> 'document_version_id' = v_document ->> 'document_version_id';
        IF v_count <> 1 THEN
            RAISE EXCEPTION 'document lineage is not closed over signed references'
                USING ERRCODE = '23514';
        END IF;
        SELECT pg_catalog.count(*) INTO v_count
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'source_records')
        WHERE value ->> 'source_id' = v_document ->> 'source_id';
        IF v_count <> 1 THEN
            RAISE EXCEPTION 'document source lineage is missing or duplicated'
                USING ERRCODE = '23514';
        END IF;
    END LOOP;

    FOR v_claim IN SELECT value FROM pg_catalog.jsonb_array_elements(v_payload -> 'claims')
    LOOP
        IF v_claim ->> 'run_id' IS DISTINCT FROM v_run ->> 'run_id' THEN
            RAISE EXCEPTION 'claim run lineage differs from RunEnvelope'
                USING ERRCODE = '23514';
        END IF;
        SELECT pg_catalog.count(*), pg_catalog.min(value::text)::jsonb
          INTO v_count, v_decision
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'decision_events')
        WHERE value ->> 'claim_id' = v_claim ->> 'claim_id';
        IF v_count <> 1 THEN
            RAISE EXCEPTION 'exactly one decision is required for each claim'
                USING ERRCODE = '23514';
        END IF;
        IF v_decision ->> 'run_id' IS DISTINCT FROM v_run ->> 'run_id'
           OR v_decision ->> 'config_hash' IS DISTINCT FROM v_config_hash
           OR v_decision ->> 'extractor_provider' IS DISTINCT FROM v_claim ->> 'extractor_provider'
           OR v_decision ->> 'judge_provider' = v_claim ->> 'extractor_provider'
        THEN
            RAISE EXCEPTION 'decision run/config/provider lineage is invalid; judge provider must differ'
                USING ERRCODE = '23514';
        END IF;
        FOR v_claim_semantic_key IN
            SELECT value FROM pg_catalog.jsonb_array_elements_text(v_claim -> 'evidence_ids')
        LOOP
            SELECT pg_catalog.count(*) INTO v_count
            FROM pg_catalog.jsonb_array_elements(commit_batch -> 'judged_evidence')
            WHERE value ->> 'evidence_id' = v_claim_semantic_key;
            IF v_count <> 1 THEN
                RAISE EXCEPTION 'claim evidence does not close over judged evidence'
                    USING ERRCODE = '23514';
            END IF;
        END LOOP;
    END LOOP;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.jsonb_array_elements(commit_batch -> 'decision_events') AS decision
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_catalog.jsonb_array_elements(v_payload -> 'claims') AS claim
            WHERE claim.value ->> 'claim_id' = decision.value ->> 'claim_id'
        )
    ) THEN
        RAISE EXCEPTION 'additional decision has no signed claim'
            USING ERRCODE = '23514';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.jsonb_array_elements(commit_batch -> 'fact_projections') AS fact
        WHERE NOT EXISTS (
            SELECT 1
            FROM pg_catalog.jsonb_array_elements(commit_batch -> 'decision_events') AS decision,
                 pg_catalog.jsonb_array_elements_text(
                     COALESCE(decision.value -> 'accepted_fact_refs', '[]'::jsonb)
                 ) AS fact_ref
            WHERE decision.value ->> 'disposition' = 'accept'
              AND fact_ref.value = fact.value ->> 'fact_id'
        )
    ) OR EXISTS (
        SELECT 1
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'decision_events') AS decision,
             pg_catalog.jsonb_array_elements_text(
                 COALESCE(decision.value -> 'accepted_fact_refs', '[]'::jsonb)
             ) AS fact_ref
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_catalog.jsonb_array_elements(commit_batch -> 'fact_projections') AS fact
            WHERE fact.value ->> 'fact_id' = fact_ref.value
        )
    ) THEN
        RAISE EXCEPTION 'accepted fact references do not equal fact projections'
            USING ERRCODE = '23514';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.jsonb_array_elements(commit_batch -> 'follow_up_tasks') AS task
        WHERE NOT EXISTS (
            SELECT 1
            FROM pg_catalog.jsonb_array_elements(commit_batch -> 'decision_events') AS decision,
                 pg_catalog.jsonb_array_elements_text(
                     COALESCE(decision.value -> 'follow_up_research_task_refs', '[]'::jsonb)
                 ) AS task_ref
            WHERE decision.value ->> 'disposition' = 'follow_up'
              AND task_ref.value = task.value ->> 'task_id'
        )
    ) OR EXISTS (
        SELECT 1
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'decision_events') AS decision,
             pg_catalog.jsonb_array_elements_text(
                 COALESCE(decision.value -> 'follow_up_research_task_refs', '[]'::jsonb)
             ) AS task_ref
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_catalog.jsonb_array_elements(commit_batch -> 'follow_up_tasks') AS task
            WHERE task.value ->> 'task_id' = task_ref.value
        )
    ) THEN
        RAISE EXCEPTION 'follow-up references do not equal supplied research tasks'
            USING ERRCODE = '23514';
    END IF;

    FOR v_fact IN
        SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> 'fact_projections')
    LOOP
        IF v_fact ->> 'run_id' IS DISTINCT FROM v_run ->> 'run_id' THEN
            RAISE EXCEPTION 'fact run lineage differs from RunEnvelope'
                USING ERRCODE = '23514';
        END IF;
        IF v_fact #>> '{qualifiers,transaction_status}' IS NOT NULL
           AND v_fact #>> '{qualifiers,transaction_status}' <> 'completed'
        THEN
            RAISE EXCEPTION 'non-completed relationship transaction cannot create a fact'
                USING ERRCODE = '23514';
        END IF;
        FOR v_claim_semantic_key IN
            SELECT value FROM pg_catalog.jsonb_array_elements_text(v_fact -> 'evidence_ids')
        LOOP
            SELECT pg_catalog.count(*) INTO v_count
            FROM pg_catalog.jsonb_array_elements(commit_batch -> 'judged_evidence')
            WHERE value ->> 'evidence_id' = v_claim_semantic_key
              AND value #>> '{entailment,verdict}' = 'entailed';
            IF v_count <> 1 THEN
                RAISE EXCEPTION 'accepted fact requires entailed judged evidence'
                    USING ERRCODE = '23514';
            END IF;
        END LOOP;
    END LOOP;

    SELECT pg_catalog.jsonb_agg(claim_key ORDER BY claim_key)
      INTO v_semantic_claim_keys
    FROM (
        SELECT DISTINCT value ->> 'semantic_digest' AS claim_key
        FROM pg_catalog.jsonb_array_elements(v_payload -> 'claims')
    ) AS claim_keys;
    v_semantic_claim_keys := COALESCE(v_semantic_claim_keys, '[]'::jsonb);

    SELECT result INTO v_result
    FROM public.commit_receipts
    WHERE semantic_artifact_digest = v_semantic_artifact_digest;
    IF FOUND THEN
        RETURN v_result;
    END IF;

    FOR v_source IN
        SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> 'source_records')
    LOOP
        IF EXISTS (
            SELECT 1 FROM public.sources
            WHERE source_id = (v_source ->> 'source_id')::uuid
              AND record IS DISTINCT FROM v_source
        ) THEN
            RAISE EXCEPTION 'source identity is immutable'
                USING ERRCODE = '23514';
        END IF;
        INSERT INTO public.sources (
            source_id, kind, authority_profile, licence, terms_url,
            source_key, source_version, record
        ) VALUES (
            (v_source ->> 'source_id')::uuid,
            v_source ->> 'kind',
            COALESCE(v_source -> 'eligibility', '{}'::jsonb),
            v_source #>> '{legal,licence,identifier}',
            v_source #>> '{legal,terms,url}',
            v_source ->> 'source_key',
            (v_source ->> 'source_version')::integer,
            v_source
        ) ON CONFLICT (source_id) DO NOTHING;
    END LOOP;

    FOR v_document IN
        SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> 'document_versions')
    LOOP
        IF EXISTS (
            SELECT 1 FROM public.document_versions
            WHERE document_version_id = (v_document ->> 'document_version_id')::uuid
              AND record IS DISTINCT FROM v_document
        ) THEN
            RAISE EXCEPTION 'document version identity is immutable'
                USING ERRCODE = '23514';
        END IF;
        INSERT INTO public.documents (document_id, source_id, url, first_seen_at)
        VALUES (
            (v_document ->> 'document_id')::uuid,
            (v_document ->> 'source_id')::uuid,
            v_document #>> '{retrieval_context,locator}',
            (v_document ->> 'fetched_at')::timestamp with time zone
        ) ON CONFLICT (document_id) DO NOTHING;
        INSERT INTO public.document_versions (
            document_version_id, document_id, sha256, blob_path, fetched_at,
            published_at, retrieval_method, http_status, source_id,
            content_digest, blob_ref, record
        ) VALUES (
            (v_document ->> 'document_version_id')::uuid,
            (v_document ->> 'document_id')::uuid,
            pg_catalog.replace(v_document ->> 'content_digest', 'sha256:', ''),
            v_document ->> 'blob_ref',
            (v_document ->> 'fetched_at')::timestamp with time zone,
            NULLIF(v_document ->> 'published_at', '')::timestamp with time zone,
            v_document #>> '{retrieval_context,mode}',
            NULL,
            (v_document ->> 'source_id')::uuid,
            v_document ->> 'content_digest',
            v_document ->> 'blob_ref',
            v_document
        ) ON CONFLICT (document_version_id) DO NOTHING;
    END LOOP;

    FOR v_proposal IN
        SELECT value FROM pg_catalog.jsonb_array_elements(v_payload -> 'evidence')
    LOOP
        SELECT value INTO STRICT v_judged
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'judged_evidence')
        WHERE value ->> 'evidence_id' = v_proposal ->> 'evidence_id';
        INSERT INTO public.evidence_spans (
            evidence_id, document_version_id, start_offset, end_offset, quoted_text,
            original_language, original_script, translated_text, translation_provenance,
            entailment, independence_group, derives_from_evidence_id, source_id, record
        ) VALUES (
            (v_judged ->> 'evidence_id')::uuid,
            (v_judged ->> 'document_version_id')::uuid,
            (v_judged ->> 'start_offset')::integer,
            (v_judged ->> 'end_offset')::integer,
            v_judged ->> 'quoted_text',
            v_judged ->> 'original_language',
            v_judged ->> 'original_script',
            v_judged ->> 'translated_text',
            v_judged -> 'translation_provenance',
            v_judged -> 'entailment',
            v_judged ->> 'independence_group',
            NULLIF(v_judged ->> 'derives_from_evidence_id', '')::uuid,
            (v_proposal ->> 'source_id')::uuid,
            v_judged
        );
    END LOOP;

    INSERT INTO public.research_runs (
        run_id, planner_principal, status, started_at, completed_at, run_config_id,
        state, config_hash, semantic_artifact_digest, attempt_number,
        predecessor_run_id, envelope
    ) VALUES (
        v_run_id,
        'nodetrust_planner'::name,
        v_run #>> '{state,state}',
        NULLIF(v_run ->> 'started_at', '')::timestamp with time zone,
        NULL,
        NULL,
        v_run -> 'state',
        v_config_hash,
        v_semantic_artifact_digest,
        (v_run ->> 'attempt_number')::integer,
        NULLIF(v_run ->> 'predecessor_run_id', '')::uuid,
        v_run
    );

    FOR v_fact IN
        SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> 'fact_projections')
    LOOP
        INSERT INTO public.entities (internal_id, type, identity_state, created_from, created_to)
        VALUES (
            (v_fact ->> 'subject_id')::uuid, 'Company', 'resolved', v_recorded_from, NULL
        ) ON CONFLICT (internal_id) DO NOTHING;
        INSERT INTO public.entities (internal_id, type, identity_state, created_from, created_to)
        VALUES (
            (v_fact ->> 'object_id')::uuid, 'Company', 'resolved', v_recorded_from, NULL
        ) ON CONFLICT (internal_id) DO NOTHING;
    END LOOP;

    FOR v_claim IN SELECT value FROM pg_catalog.jsonb_array_elements(v_payload -> 'claims')
    LOOP
        INSERT INTO public.claims (
            claim_id, subject_ref, predicate, object_ref, qualifiers, run_id,
            extractor_provider, extractor_version, extractor_model, prompt_version,
            semantic_digest, planner_principal, record
        ) VALUES (
            (v_claim ->> 'claim_id')::uuid,
            v_claim -> 'subject_ref',
            v_claim ->> 'predicate',
            v_claim -> 'object_ref',
            COALESCE(v_claim -> 'qualifiers', '{}'::jsonb),
            v_run_id,
            v_claim ->> 'extractor_provider',
            v_claim ->> 'extractor_version',
            v_claim ->> 'extractor_model',
            v_claim ->> 'prompt_version',
            v_claim ->> 'semantic_digest',
            'nodetrust_planner'::name,
            v_claim
        );
        FOR v_claim_semantic_key IN
            SELECT value FROM pg_catalog.jsonb_array_elements_text(v_claim -> 'evidence_ids')
        LOOP
            INSERT INTO public.claim_evidence (claim_id, evidence_id)
            VALUES ((v_claim ->> 'claim_id')::uuid, v_claim_semantic_key::uuid);
        END LOOP;
    END LOOP;

    FOR v_decision IN
        SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> 'decision_events')
    LOOP
        INSERT INTO public.decision_events (
            decision_id, claim_id, outcome, reason_code, policy_version,
            decided_at, adjudicator_model, record
        ) VALUES (
            (v_decision ->> 'decision_id')::uuid,
            (v_decision ->> 'claim_id')::uuid,
            v_decision ->> 'disposition',
            v_decision #>> '{reason_codes,0}',
            v_decision ->> 'policy_version',
            (v_decision ->> 'decided_at')::timestamp with time zone,
            pg_catalog.jsonb_build_object('provider', v_decision ->> 'judge_provider'),
            v_decision
        );
        INSERT INTO public.outbox_events (
            aggregate_type, aggregate_id, event_type, payload, occurred_at
        ) VALUES (
            'decision', (v_decision ->> 'decision_id')::uuid, 'decision.recorded',
            v_decision, (v_decision ->> 'decided_at')::timestamp with time zone
        );
    END LOOP;

    FOR v_fact IN
        SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> 'fact_projections')
    LOOP
        v_claim := NULL;
        v_decision_id := NULL;
        FOR v_decision IN
            SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> 'decision_events')
        LOOP
            IF v_decision ->> 'disposition' = 'accept'
               AND COALESCE(v_decision -> 'accepted_fact_refs', '[]'::jsonb)
                    ? (v_fact ->> 'fact_id')
            THEN
                SELECT value INTO STRICT v_claim
                FROM pg_catalog.jsonb_array_elements(v_payload -> 'claims')
                WHERE value ->> 'claim_id' = v_decision ->> 'claim_id';
                v_decision_id := (v_decision ->> 'decision_id')::uuid;
                EXIT;
            END IF;
        END LOOP;
        IF v_claim IS NULL OR v_decision_id IS NULL THEN
            RAISE EXCEPTION 'fact has no accepting decision'
                USING ERRCODE = '23514';
        END IF;
        v_claim_semantic_key := v_claim ->> 'semantic_digest';
        INSERT INTO public.fact_versions (
            fact_id, version_no, subject_id, predicate, object_id, qualifiers,
            valid_from, valid_to, date_unknown_reason, recorded_from, recorded_to,
            status, percentage, percentage_unknown_reason, currency,
            retirement_evidence_id, policy_version, extractor_version,
            taxonomy_version, run_id, semantic_artifact_digest, semantic_claim_key,
            claim_id, decision_id, record
        ) VALUES (
            (v_fact ->> 'fact_id')::uuid,
            (v_fact ->> 'version_no')::integer,
            (v_fact ->> 'subject_id')::uuid,
            v_fact ->> 'predicate',
            (v_fact ->> 'object_id')::uuid,
            COALESCE(v_fact -> 'qualifiers', '{}'::jsonb),
            NULLIF(v_fact ->> 'valid_from', '')::date,
            NULLIF(v_fact ->> 'valid_to', '')::date,
            v_fact ->> 'date_unknown_reason',
            (v_fact ->> 'recorded_from')::timestamp with time zone,
            NULLIF(v_fact ->> 'recorded_to', '')::timestamp with time zone,
            v_fact ->> 'status',
            NULLIF(v_fact #>> '{qualifiers,percentage}', '')::numeric,
            COALESCE(v_fact #>> '{qualifiers,percentage_unknown_reason}', 'not_applicable'),
            v_fact #>> '{qualifiers,currency}',
            NULLIF(v_fact ->> 'retirement_evidence_id', '')::uuid,
            v_fact ->> 'policy_version',
            v_fact ->> 'extractor_version',
            v_fact ->> 'taxonomy_version',
            v_run_id,
            v_semantic_artifact_digest,
            v_claim_semantic_key,
            (v_claim ->> 'claim_id')::uuid,
            v_decision_id,
            v_fact
        );
        FOR v_claim_semantic_key IN
            SELECT value FROM pg_catalog.jsonb_array_elements_text(v_fact -> 'evidence_ids')
        LOOP
            INSERT INTO public.fact_evidence (fact_id, version_no, evidence_id)
            VALUES (
                (v_fact ->> 'fact_id')::uuid,
                (v_fact ->> 'version_no')::integer,
                v_claim_semantic_key::uuid
            );
        END LOOP;
        INSERT INTO public.outbox_events (
            aggregate_type, aggregate_id, event_type, payload, occurred_at
        ) VALUES (
            'fact', (v_fact ->> 'fact_id')::uuid, 'fact.accepted',
            v_fact, (v_fact ->> 'recorded_from')::timestamp with time zone
        );
    END LOOP;

    FOR v_task IN
        SELECT value FROM pg_catalog.jsonb_array_elements(commit_batch -> 'follow_up_tasks')
    LOOP
        SELECT (value ->> 'decision_id')::uuid INTO v_decision_id
        FROM pg_catalog.jsonb_array_elements(commit_batch -> 'decision_events')
        WHERE COALESCE(value -> 'follow_up_research_task_refs', '[]'::jsonb)
            ? (v_task ->> 'task_id');
        INSERT INTO public.research_tasks (
            task_id, run_id, decision_id, status, payload, created_at
        ) VALUES (
            (v_task ->> 'task_id')::uuid,
            v_run_id,
            v_decision_id,
            'pending',
            v_task,
            v_recorded_from
        );
        INSERT INTO public.outbox_events (
            aggregate_type, aggregate_id, event_type, payload, occurred_at
        ) VALUES (
            'research_task', (v_task ->> 'task_id')::uuid, 'research_task.recorded',
            v_task, v_recorded_from
        );
    END LOOP;

    v_result := pg_catalog.jsonb_build_object(
        'status', 'committed',
        'run_id', v_run ->> 'run_id',
        'semantic_artifact_digest', v_semantic_artifact_digest,
        'fact_count', pg_catalog.jsonb_array_length(commit_batch -> 'fact_projections'),
        'decision_count', pg_catalog.jsonb_array_length(commit_batch -> 'decision_events'),
        'follow_up_count', pg_catalog.jsonb_array_length(commit_batch -> 'follow_up_tasks')
    );
    INSERT INTO public.commit_receipts (
        semantic_artifact_digest, semantic_claim_keys, result
    ) VALUES (v_semantic_artifact_digest, v_semantic_claim_keys, v_result);
    RETURN v_result;
END
$function$;

ALTER FUNCTION public.commit_claimset(jsonb) OWNER TO nodetrust_commit_function_owner;
