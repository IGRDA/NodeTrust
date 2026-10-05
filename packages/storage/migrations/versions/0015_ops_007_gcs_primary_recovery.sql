-- OPS-007: GCS-primary recovery closure replaces the local-medium completion gate.
--
-- This is deliberately a forward-only replacement of the SECURITY DEFINER function.
-- It preserves the existing lineage, outbox, artifact, immutable-manifest, and role
-- guarantees while making a closed, verified GCS publication the recovery predicate.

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
           'publication', 'cloud_publication', 'verification', 'status', 'restorable',
           'invalidation', 'created_at'
       ]
       OR (
           SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(recovery_checkpoint)
       ) <> 25
       OR pg_catalog.jsonb_typeof(recovery_checkpoint -> 'recovery_manifest_artifact_id')
            <> 'string'
       OR recovery_checkpoint ->> 'recovery_manifest_artifact_id' = ''
       OR recovery_checkpoint ->> 'status' <> 'verified'
       OR recovery_checkpoint -> 'restorable' IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint -> 'invalidation' IS DISTINCT FROM 'null'::jsonb
       OR recovery_checkpoint #>> '{publication,status}' <> 'published'
       OR recovery_checkpoint #>> '{publication,method}' <> 'conditional_create'
       OR recovery_checkpoint #> '{publication,manifest_published_last}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #>> '{verification,status}' <> 'verified'
       OR recovery_checkpoint #> '{verification,archive_verified}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{verification,artifact_manifest_verified}'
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
        RAISE EXCEPTION 'completed requires one closed verified restorable GCS recovery checkpoint'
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
            <> COALESCE(
                (
                    SELECT pg_catalog.regexp_replace(migration.version, '[.]sql$', '')
                    FROM public.nodetrust_schema_migrations AS migration
                    ORDER BY migration.version DESC
                    LIMIT 1
                ),
                ''
            )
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

    IF pg_catalog.jsonb_typeof(recovery_checkpoint -> 'failure_domain') <> 'object'
       OR (
           SELECT pg_catalog.count(*)
           FROM pg_catalog.jsonb_object_keys(recovery_checkpoint -> 'failure_domain')
       ) <> 3
       OR NOT (recovery_checkpoint -> 'failure_domain') ?& ARRAY[
           'kind', 'covered_failures', 'gcs_target'
       ]
       OR recovery_checkpoint #>> '{failure_domain,kind}' <> 'gcs_primary_recovery'
       OR pg_catalog.jsonb_typeof(recovery_checkpoint #> '{failure_domain,covered_failures}')
            <> 'array'
       OR NOT (recovery_checkpoint #> '{failure_domain,covered_failures}') ?& ARRAY[
           'process_or_container_failure', 'postgresql_or_colima_volume_loss',
           'primary_host_disk_loss'
       ]
       OR pg_catalog.jsonb_typeof(recovery_checkpoint #> '{failure_domain,gcs_target}')
            <> 'object'
       OR (
           SELECT pg_catalog.count(*)
           FROM pg_catalog.jsonb_object_keys(recovery_checkpoint #> '{failure_domain,gcs_target}')
       ) <> 7
       OR NOT (recovery_checkpoint #> '{failure_domain,gcs_target}') ?& ARRAY[
           'project_id', 'bucket_name', 'location', 'public_access_prevention',
           'uniform_bucket_level_access', 'versioning_enabled', 'encryption_scheme'
       ]
       OR NULLIF(recovery_checkpoint #>> '{failure_domain,gcs_target,project_id}', '') IS NULL
       OR NULLIF(recovery_checkpoint #>> '{failure_domain,gcs_target,bucket_name}', '') IS NULL
       OR recovery_checkpoint #>> '{failure_domain,gcs_target,location}' <> 'EU'
       OR recovery_checkpoint #> '{failure_domain,gcs_target,public_access_prevention}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{failure_domain,gcs_target,uniform_bucket_level_access}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #> '{failure_domain,gcs_target,versioning_enabled}'
            IS DISTINCT FROM 'true'::jsonb
       OR recovery_checkpoint #>> '{failure_domain,gcs_target,encryption_scheme}'
            <> 'google_managed'
    THEN
        RAISE EXCEPTION 'recovery checkpoint lacks the approved protected EU GCS failure domain'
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

    IF pg_catalog.jsonb_typeof(recovery_checkpoint -> 'cloud_publication') <> 'object'
       OR (
           SELECT pg_catalog.count(*)
           FROM pg_catalog.jsonb_object_keys(recovery_checkpoint -> 'cloud_publication')
       ) <> 4
       OR NOT (recovery_checkpoint -> 'cloud_publication') ?& ARRAY[
           'content_objects', 'manifest_object_name', 'manifest_generation',
           'manifest_published_last'
       ]
       OR pg_catalog.jsonb_typeof(recovery_checkpoint #> '{cloud_publication,content_objects}')
            <> 'array'
       OR pg_catalog.jsonb_array_length(
           recovery_checkpoint #> '{cloud_publication,content_objects}'
       ) <> (recovery_checkpoint #>> '{artifact_root,artifact_count}')::integer + 1
       OR NULLIF(recovery_checkpoint #>> '{cloud_publication,manifest_object_name}', '') IS NULL
       OR recovery_checkpoint #> '{cloud_publication,manifest_published_last}'
            IS DISTINCT FROM 'true'::jsonb
       OR (recovery_checkpoint #>> '{cloud_publication,manifest_generation}')::bigint
            <> pg_catalog.jsonb_array_length(
                recovery_checkpoint #> '{cloud_publication,content_objects}'
            ) + 1
       OR EXISTS (
           SELECT 1
           FROM pg_catalog.jsonb_array_elements(
               recovery_checkpoint #> '{cloud_publication,content_objects}'
           ) AS object
           WHERE pg_catalog.jsonb_typeof(object.value) <> 'object'
              OR (
                  SELECT pg_catalog.count(*)
                  FROM pg_catalog.jsonb_object_keys(object.value)
              ) <> 5
              OR NOT object.value ?& ARRAY[
                  'object_name', 'generation', 'sha256', 'size_bytes', 'read_back_verified'
              ]
              OR NULLIF(object.value ->> 'object_name', '') IS NULL
              OR (object.value ->> 'generation')::bigint < 1
              OR object.value ->> 'sha256' !~ '^[0-9a-f]{64}$'
              OR (object.value ->> 'size_bytes')::bigint < 0
              OR object.value -> 'read_back_verified' IS DISTINCT FROM 'true'::jsonb
       )
       OR (
           SELECT pg_catalog.count(DISTINCT object.value ->> 'object_name')
           FROM pg_catalog.jsonb_array_elements(
               recovery_checkpoint #> '{cloud_publication,content_objects}'
           ) AS object
       ) <> pg_catalog.jsonb_array_length(
           recovery_checkpoint #> '{cloud_publication,content_objects}'
       )
       OR NOT EXISTS (
           SELECT 1
           FROM pg_catalog.jsonb_array_elements(
               recovery_checkpoint #> '{cloud_publication,content_objects}'
           ) AS object
           WHERE object.value ->> 'object_name' LIKE 'checkpoints/%/content/database.dump'
             AND object.value ->> 'sha256' = recovery_checkpoint #>> '{archive,digest}'
             AND (object.value ->> 'size_bytes')::bigint
                 = (recovery_checkpoint #>> '{archive,size_bytes}')::bigint
             AND object.value -> 'read_back_verified' = 'true'::jsonb
       )
       OR EXISTS (
           SELECT 1
           FROM pg_catalog.jsonb_array_elements(
               recovery_checkpoint #> '{artifact_root,artifacts}'
           ) AS artifact
           WHERE NOT EXISTS (
               SELECT 1
               FROM pg_catalog.jsonb_array_elements(
                   recovery_checkpoint #> '{cloud_publication,content_objects}'
               ) AS object
               WHERE object.value ->> 'object_name'
                         LIKE 'checkpoints/%/content/artifacts/%'
                 AND object.value ->> 'object_name'
                         LIKE ('%' || (artifact.value ->> 'artifact_id'))
                 AND object.value ->> 'sha256' = artifact.value ->> 'digest'
                 AND (object.value ->> 'size_bytes')::bigint
                       = (artifact.value ->> 'size_bytes')::bigint
                 AND object.value -> 'read_back_verified' = 'true'::jsonb
           )
       )
    THEN
        RAISE EXCEPTION 'recovery checkpoint cloud publication closure is invalid'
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
            'failure_domain', 'gcs_eu_multi_region_primary_recovery',
            'transaction_high_water_durable', true,
            'artifact_digests_verified', true,
            'postgres_archive_verified', true,
            'closed_manifest_verified', true,
            'cloud_target_verified', true,
            'cloud_content_read_back_verified', true,
            'cloud_manifest_published_last', true,
            'cloud_object_versioning_verified', true,
            'cloud_public_access_prevention_verified', true,
            'cloud_uniform_bucket_level_access_verified', true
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

CREATE OR REPLACE VIEW public.api_completed_run_envelopes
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
  AND checkpoint.manifest #>> '{failure_domain,kind}' = 'gcs_primary_recovery'
  AND checkpoint.manifest #>> '{failure_domain,gcs_target,location}' = 'EU'
  AND checkpoint.manifest #> '{failure_domain,gcs_target,public_access_prevention}'
      = 'true'::jsonb
  AND checkpoint.manifest #> '{failure_domain,gcs_target,uniform_bucket_level_access}'
      = 'true'::jsonb
  AND checkpoint.manifest #> '{failure_domain,gcs_target,versioning_enabled}'
      = 'true'::jsonb
  AND checkpoint.manifest #>> '{publication,status}' = 'published'
  AND checkpoint.manifest #>> '{publication,method}' = 'conditional_create'
  AND checkpoint.manifest #> '{publication,manifest_published_last}' = 'true'::jsonb
  AND checkpoint.manifest #> '{cloud_publication,manifest_published_last}' = 'true'::jsonb
  AND checkpoint.manifest #>> '{verification,status}' = 'verified'
  AND checkpoint.manifest #> '{verification,read_back_verified}' = 'true'::jsonb
  AND run.envelope #>> '{state,checkpoint_verification,recovery_manifest_artifact_id}'
      = checkpoint.manifest ->> 'recovery_manifest_artifact_id'
  AND run.completed_at =
      (checkpoint.manifest #>> '{verification,verified_at}')::timestamp with time zone;

ALTER VIEW public.api_completed_run_envelopes OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_completed_run_envelopes FROM PUBLIC;
GRANT SELECT ON public.api_completed_run_envelopes TO nodetrust_api;
