-- CTR-024 / CTR-026 / CTR-034: verified completed-run and citation projection.

CREATE OR REPLACE FUNCTION public.complete_recovery_checkpoint(recovery_checkpoint jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_checkpoint_id uuid;
    v_manifest_artifact_id uuid;
    v_run_id uuid;
    v_verified_at timestamp with time zone;
    v_high_water bigint;
    v_run public.research_runs%ROWTYPE;
    v_existing_manifest jsonb;
    v_completed_state jsonb;
    v_completed_envelope jsonb;
BEGIN
    IF pg_catalog.jsonb_typeof(recovery_checkpoint) <> 'object'
       OR NOT recovery_checkpoint ?& ARRAY[
           'schema_version', 'checkpoint_id', 'recovery_manifest_artifact_id', 'run_id',
           'config_hash', 'run_envelope_schema_version', 'database_schema_version', 'migration',
           'world_clock', 'source_snapshot', 'archive', 'artifact_root',
           'outbox_high_water_mark', 'deletion_control', 'failure_domain',
           'copy_verification', 'compatibility_verification', 'restore_verification',
           'publication', 'verification', 'status', 'restorable', 'invalidation', 'created_at'
       ]
       OR (
           SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(recovery_checkpoint)
       ) <> 24
       OR pg_catalog.jsonb_typeof(recovery_checkpoint -> 'recovery_manifest_artifact_id')
            <> 'string'
       OR recovery_checkpoint ->> 'recovery_manifest_artifact_id' = ''
       OR recovery_checkpoint ->> 'status' <> 'verified'
       OR recovery_checkpoint -> 'restorable' IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint -> 'invalidation' IS DISTINCT FROM 'null'::jsonb
       OR recovery_checkpoint #>> '{publication,status}' <> 'published'
       OR recovery_checkpoint #>> '{publication,method}' <> 'atomic_rename'
       OR recovery_checkpoint #> '{publication,manifest_published_last}'
            IS DISTINCT FROM 'true'::jsonb
       OR (recovery_checkpoint #>> '{publication,content_publication_sequence}')::integer
            >= (recovery_checkpoint #>> '{publication,manifest_publication_sequence}')::integer
       OR NULLIF(recovery_checkpoint #>> '{publication,manifest_directory_synced_at}', '') IS NULL
       OR NULLIF(recovery_checkpoint #>> '{publication,content_directory_synced_at}', '') IS NULL
       OR recovery_checkpoint #>> '{verification,status}' <> 'verified'
       OR recovery_checkpoint #> '{verification,archive_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{verification,artifact_manifest_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{verification,second_medium_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{verification,read_back_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{verification,compatibility_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{verification,restore_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #>> '{copy_verification,status}' <> 'verified'
       OR recovery_checkpoint #>> '{compatibility_verification,status}' <> 'verified'
       OR recovery_checkpoint #>> '{restore_verification,status}' <> 'verified'
    THEN
        RAISE EXCEPTION 'completed requires one closed verified restorable recovery checkpoint'
            USING ERRCODE = '23514';
    END IF;

    v_checkpoint_id := (recovery_checkpoint ->> 'checkpoint_id')::uuid;
    v_manifest_artifact_id :=
        (recovery_checkpoint ->> 'recovery_manifest_artifact_id')::uuid;
    v_run_id := (recovery_checkpoint ->> 'run_id')::uuid;
    v_verified_at :=
        (recovery_checkpoint #>> '{verification,verified_at}')::timestamp with time zone;

    SELECT * INTO v_run
    FROM public.research_runs
    WHERE run_id = v_run_id
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'recovery checkpoint run lineage is absent'
            USING ERRCODE = '23514';
    END IF;

    IF recovery_checkpoint ->> 'config_hash' IS DISTINCT FROM v_run.config_hash
       OR recovery_checkpoint ->> 'run_envelope_schema_version'
            IS DISTINCT FROM v_run.envelope ->> 'schema_version'
       OR recovery_checkpoint #>> '{source_snapshot,source_snapshot_id}'
            IS DISTINCT FROM v_run.envelope #>> '{source_snapshot,snapshot_id}'
       OR recovery_checkpoint #>> '{source_snapshot,digest}'
            IS DISTINCT FROM v_run.envelope #>> '{source_snapshot,digest}'
       OR recovery_checkpoint #>> '{migration,migration_set_id}'
            <> 'nodetrust-storage-migrations'
       OR recovery_checkpoint #>> '{migration,head_revision}'
            <> '0006_completed_run_citation_projection'
       OR recovery_checkpoint #>> '{migration,digest_algorithm}' <> 'sha256'
       OR recovery_checkpoint #>> '{migration,digest}' !~ '^[0-9a-f]{64}$'
       OR recovery_checkpoint #>> '{world_clock,as_of}' IS NULL
       OR recovery_checkpoint #>> '{world_clock,digest}' !~ '^[0-9a-f]{64}$'
    THEN
        RAISE EXCEPTION 'recovery checkpoint run/config/snapshot lineage is inconsistent'
            USING ERRCODE = '23514';
    END IF;

    IF COALESCE(
           NULLIF(v_run.state ->> 'checkpoint_id', ''),
           NULLIF(v_run.state #>> '{checkpoint_verification,checkpoint_id}', '')
       )::uuid IS DISTINCT FROM v_checkpoint_id
       OR (
           v_run.state ->> 'state' = 'checkpointing'
           AND v_run.state ->> 'verification_state' <> 'pending'
       )
       OR v_run.state ->> 'state' NOT IN ('checkpointing', 'completed')
    THEN
        RAISE EXCEPTION 'recovery checkpoint identity does not match the authoritative run state'
            USING ERRCODE = '23514';
    END IF;

    SELECT COALESCE(pg_catalog.max(event_id), 0) INTO v_high_water
    FROM public.outbox_events;
    IF (recovery_checkpoint ->> 'outbox_high_water_mark')::bigint
            IS DISTINCT FROM v_high_water
       OR (recovery_checkpoint #>> '{archive,included_outbox_high_water_mark}')::bigint
            IS DISTINCT FROM v_high_water
       OR (recovery_checkpoint #>> '{restore_verification,graph_rebuild,through_event_id}')::bigint
            IS DISTINCT FROM v_high_water
       OR (recovery_checkpoint #>> '{restore_verification,graph_rebuild,start_event_id}')::bigint
            <> 0
       OR recovery_checkpoint #> '{restore_verification,graph_rebuild,semantic_equality_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #>> '{archive,included_run_id}' IS DISTINCT FROM v_run_id::text
       OR recovery_checkpoint #>> '{archive,included_run_state}' <> 'checkpointing'
    THEN
        RAISE EXCEPTION 'recovery archive and outbox high-water proof are inconsistent'
            USING ERRCODE = '23514';
    END IF;

    IF recovery_checkpoint #>> '{failure_domain,primary_store,physical_store_id}'
            IS NOT DISTINCT FROM
            recovery_checkpoint #>> '{failure_domain,recovery_store,physical_store_id}'
       OR recovery_checkpoint #>> '{failure_domain,primary_store,identity_basis}'
            NOT IN ('os_physical_store_id', 'hardware_device_id')
       OR recovery_checkpoint #>> '{failure_domain,recovery_store,identity_basis}'
            NOT IN ('os_physical_store_id', 'hardware_device_id')
       OR recovery_checkpoint #>> '{failure_domain,recovery_store,medium_kind}'
            <> 'external_local_medium'
       OR recovery_checkpoint #>> '{failure_domain,recovery_store,encryption,status}'
            <> 'verified'
       OR recovery_checkpoint #> '{failure_domain,preflight,physical_store_identity_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{failure_domain,preflight,encryption_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{failure_domain,preflight,capacity_sufficient}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #>> '{failure_domain,preflight,status}' <> 'verified'
    THEN
        RAISE EXCEPTION 'recovery checkpoint lacks a distinct encrypted physical failure domain'
            USING ERRCODE = '23514';
    END IF;

    IF recovery_checkpoint #>> '{copy_verification,archive,object_id}'
            IS DISTINCT FROM recovery_checkpoint #>> '{archive,archive_id}'
       OR recovery_checkpoint #>> '{copy_verification,archive,expected_digest}'
            IS DISTINCT FROM recovery_checkpoint #>> '{archive,digest}'
       OR recovery_checkpoint #>> '{copy_verification,archive,read_back_digest}'
            IS DISTINCT FROM recovery_checkpoint #>> '{archive,digest}'
       OR (recovery_checkpoint #>> '{copy_verification,archive,expected_size_bytes}')::bigint
            IS DISTINCT FROM (recovery_checkpoint #>> '{archive,size_bytes}')::bigint
       OR (recovery_checkpoint #>> '{copy_verification,archive,read_back_size_bytes}')::bigint
            IS DISTINCT FROM (recovery_checkpoint #>> '{archive,size_bytes}')::bigint
       OR recovery_checkpoint #>> '{copy_verification,archive,result}' <> 'match'
       OR EXISTS (
           SELECT 1
           FROM pg_catalog.jsonb_array_elements(
               recovery_checkpoint #> '{artifact_root,artifacts}'
           ) AS artifact
           WHERE NOT EXISTS (
               SELECT 1
               FROM pg_catalog.jsonb_array_elements(
                   recovery_checkpoint #> '{copy_verification,artifacts}'
               ) AS proof
               WHERE proof.value ->> 'object_id' = artifact.value ->> 'artifact_id'
                 AND proof.value ->> 'expected_digest' = artifact.value ->> 'digest'
                 AND proof.value ->> 'read_back_digest' = artifact.value ->> 'digest'
                 AND (proof.value ->> 'expected_size_bytes')::bigint
                       = (artifact.value ->> 'size_bytes')::bigint
                 AND (proof.value ->> 'read_back_size_bytes')::bigint
                       = (artifact.value ->> 'size_bytes')::bigint
                 AND proof.value ->> 'result' = 'match'
           )
       )
       OR EXISTS (
           SELECT 1
           FROM pg_catalog.jsonb_array_elements(v_run.envelope -> 'artifacts') AS run_artifact
           WHERE NOT EXISTS (
               SELECT 1
               FROM pg_catalog.jsonb_array_elements(
                   recovery_checkpoint #> '{artifact_root,artifacts}'
               ) AS retained
               WHERE retained.value ->> 'artifact_id' = run_artifact.value ->> 'artifact_id'
                 AND retained.value ->> 'artifact_type' = run_artifact.value ->> 'artifact_type'
                 AND retained.value ->> 'digest' = run_artifact.value ->> 'digest'
                 AND retained.value ->> 'size_bytes' = run_artifact.value ->> 'size_bytes'
           )
       )
    THEN
        RAISE EXCEPTION 'recovery checkpoint artifact read-back closure is invalid'
            USING ERRCODE = '23514';
    END IF;

    INSERT INTO public.recovery_checkpoints (
        checkpoint_id, run_id, status, restorable, manifest, manifest_digest, created_at
    ) VALUES (
        v_checkpoint_id,
        v_run_id,
        'verified',
        true,
        recovery_checkpoint,
        recovery_checkpoint #>> '{publication,manifest_digest}',
        (recovery_checkpoint ->> 'created_at')::timestamp with time zone
    ) ON CONFLICT (checkpoint_id) DO NOTHING;

    SELECT manifest INTO v_existing_manifest
    FROM public.recovery_checkpoints
    WHERE checkpoint_id = v_checkpoint_id;
    IF v_existing_manifest IS DISTINCT FROM recovery_checkpoint THEN
        RAISE EXCEPTION 'immutable recovery checkpoint identity cannot be replaced'
            USING ERRCODE = '23514';
    END IF;

    IF v_run.state ->> 'state' = 'completed' THEN
        IF v_run.envelope #>> '{state,checkpoint_verification,recovery_manifest_artifact_id}'
                IS DISTINCT FROM v_manifest_artifact_id::text
           OR v_run.completed_at IS DISTINCT FROM v_verified_at
        THEN
            RAISE EXCEPTION 'completed run differs from its immutable checkpoint'
                USING ERRCODE = '23514';
        END IF;
        RETURN recovery_checkpoint;
    END IF;

    v_completed_state := pg_catalog.jsonb_build_object(
        'state', 'completed',
        'checkpoint_verification', pg_catalog.jsonb_build_object(
            'checkpoint_id', v_checkpoint_id,
            'recovery_manifest_artifact_id', v_manifest_artifact_id,
            'verified_at', recovery_checkpoint #>> '{verification,verified_at}',
            'failure_domain', 'physically_distinct_encrypted_local_medium',
            'transaction_high_water_durable', true,
            'artifact_digests_verified', true,
            'postgres_archive_verified', true,
            'closed_manifest_verified', true,
            'encryption_verified', true,
            'distinct_medium_verified', true,
            'second_medium_read_back_verified', true,
            'manifest_published_last', true,
            'directory_synced', true
        )
    );
    v_completed_envelope := pg_catalog.jsonb_set(
        pg_catalog.jsonb_set(
            pg_catalog.jsonb_set(v_run.envelope, '{state}', v_completed_state),
            '{finished_at}',
            pg_catalog.to_jsonb(recovery_checkpoint #>> '{verification,verified_at}')
        ),
        '{recorded_to}',
        pg_catalog.to_jsonb(recovery_checkpoint #>> '{verification,verified_at}')
    );

    UPDATE public.research_runs
    SET status = 'completed',
        state = v_completed_state,
        completed_at = v_verified_at,
        envelope = v_completed_envelope
    WHERE run_id = v_run_id;
    RETURN recovery_checkpoint;
END
$function$;

ALTER FUNCTION public.complete_recovery_checkpoint(jsonb)
    OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.complete_recovery_checkpoint(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.complete_recovery_checkpoint(jsonb) TO nodetrust_committer;

DROP VIEW public.api_citation_paths;

CREATE VIEW public.api_completed_run_envelopes
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    run.run_id,
    run.envelope,
    run.config_hash,
    checkpoint.checkpoint_id,
    (checkpoint.manifest ->> 'recovery_manifest_artifact_id')::uuid
        AS recovery_manifest_artifact_id,
    (checkpoint.manifest #>> '{world_clock,as_of}')::timestamp with time zone
        AS world_clock_as_of,
    (checkpoint.manifest #>> '{verification,verified_at}')::timestamp with time zone
        AS checkpoint_verified_at
FROM public.research_runs AS run
JOIN public.recovery_checkpoints AS checkpoint
  ON checkpoint.run_id = run.run_id
 AND checkpoint.checkpoint_id =
     (run.state #>> '{checkpoint_verification,checkpoint_id}')::uuid
WHERE run.status = 'completed'
  AND run.state ->> 'state' = 'completed'
  AND run.envelope #>> '{state,state}' = 'completed'
  AND checkpoint.status = 'verified'
  AND checkpoint.restorable
  AND checkpoint.manifest ->> 'status' = 'verified'
  AND checkpoint.manifest -> 'restorable' = 'true'::jsonb
  AND checkpoint.manifest -> 'invalidation' = 'null'::jsonb
  AND checkpoint.manifest #>> '{publication,status}' = 'published'
  AND checkpoint.manifest #> '{publication,manifest_published_last}' = 'true'::jsonb
  AND checkpoint.manifest #>> '{verification,status}' = 'verified'
  AND checkpoint.manifest #> '{verification,second_medium_verified}' = 'true'::jsonb
  AND checkpoint.manifest #> '{verification,read_back_verified}' = 'true'::jsonb
  AND run.envelope #>> '{state,checkpoint_verification,recovery_manifest_artifact_id}'
      = checkpoint.manifest ->> 'recovery_manifest_artifact_id'
  AND run.completed_at =
      (checkpoint.manifest #>> '{verification,verified_at}')::timestamp with time zone;

CREATE VIEW public.api_citation_paths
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
    completed.checkpoint_verified_at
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

ALTER VIEW public.api_completed_run_envelopes OWNER TO nodetrust_commit_function_owner;
ALTER VIEW public.api_citation_paths OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_completed_run_envelopes, public.api_citation_paths FROM PUBLIC;
GRANT SELECT ON public.api_completed_run_envelopes, public.api_citation_paths TO nodetrust_api;
