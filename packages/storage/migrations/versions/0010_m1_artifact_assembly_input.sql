-- CTR-035 / ADR-0056: immutable completed-run scorer-input closure.
--
-- The committer is the sole writer.  The API receives one bounded snapshot and
-- cannot select the backing table or any generic retained-blob relation.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE public.m1_artifact_assembly_inputs (
    run_id uuid PRIMARY KEY REFERENCES public.research_runs (run_id) ON DELETE RESTRICT,
    artifact_input jsonb NOT NULL,
    recorded_at timestamp with time zone NOT NULL DEFAULT statement_timestamp()
);

ALTER TABLE public.m1_artifact_assembly_inputs OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.m1_artifact_assembly_inputs FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.record_m1_artifact_assembly_input(artifact_input jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_run_id uuid;
    v_envelope jsonb;
    v_config_hash text;
    v_semantic_digest text;
    v_observed jsonb;
    v_record jsonb;
    v_fact jsonb;
    v_reference jsonb;
    v_evaluation jsonb;
    v_metric jsonb;
    v_artifact jsonb;
    v_artifact_bytes bytea;
    v_key text;
    v_artifact_id text;
    v_evidence_id text;
    v_relative_path text;
    v_digest text;
    v_size integer;
BEGIN
    IF pg_catalog.jsonb_typeof(artifact_input) <> 'object'
       OR artifact_input ?| ARRAY[
            'run_envelope_digest', 'credential', 'credentials', 'sealed', 'gold', 'path', 'blob_ref'
       ]
       OR (SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(artifact_input)) <> 6
       OR EXISTS (
           SELECT 1 FROM pg_catalog.jsonb_object_keys(artifact_input) AS key_name
           WHERE key_name NOT IN (
               'schema_version', 'run_envelope', 'observed_status', 'public_run_records',
               'public_evaluation_records', 'evidence_artifacts'
           )
       )
       OR artifact_input ->> 'schema_version' <> '1.0.0'
       OR pg_catalog.jsonb_typeof(artifact_input -> 'run_envelope') <> 'object'
       OR pg_catalog.jsonb_typeof(artifact_input -> 'observed_status') <> 'object'
       OR pg_catalog.jsonb_typeof(artifact_input -> 'public_run_records') <> 'array'
       OR pg_catalog.jsonb_typeof(artifact_input -> 'public_evaluation_records') <> 'array'
       OR pg_catalog.jsonb_typeof(artifact_input -> 'evidence_artifacts') <> 'array'
       OR pg_catalog.jsonb_array_length(artifact_input -> 'public_run_records') NOT BETWEEN 1 AND 10000
       OR pg_catalog.jsonb_array_length(artifact_input -> 'public_evaluation_records') NOT BETWEEN 1 AND 10000
       OR pg_catalog.jsonb_array_length(artifact_input -> 'evidence_artifacts') NOT BETWEEN 1 AND 10000
    THEN
        RAISE EXCEPTION 'M1 artifact assembly input is not a closed bounded object'
            USING ERRCODE = '23514';
    END IF;

    v_observed := artifact_input -> 'observed_status';
    IF v_observed ? 'run_envelope_digest'
       OR (SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(v_observed)) <> 7
       OR EXISTS (
           SELECT 1 FROM pg_catalog.jsonb_object_keys(v_observed) AS key_name
           WHERE key_name NOT IN (
               'schema_version', 'run_id', 'state', 'config_hash', 'semantic_digest',
               'dataset', 'evaluation_scope'
           )
       )
       OR v_observed ->> 'schema_version' <> '1.0.0'
       OR v_observed ->> 'state' <> 'completed'
       OR pg_catalog.jsonb_typeof(v_observed -> 'dataset') <> 'object'
       OR pg_catalog.jsonb_typeof(v_observed -> 'evaluation_scope') <> 'array'
       OR pg_catalog.jsonb_array_length(v_observed -> 'evaluation_scope') NOT BETWEEN 1 AND 16
    THEN
        RAISE EXCEPTION 'M1 artifact assembly observed status is invalid'
            USING ERRCODE = '23514';
    END IF;

    BEGIN
        v_run_id := (v_observed ->> 'run_id')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION 'M1 artifact assembly observed run identifier is invalid'
            USING ERRCODE = '23514';
    END;

    SELECT completed.envelope, completed.config_hash,
           completed.envelope #>> '{semantic_projection,semantic_digest}'
      INTO v_envelope, v_config_hash, v_semantic_digest
      FROM public.api_completed_run_envelopes AS completed
     WHERE completed.run_id = v_run_id;
    IF NOT FOUND
       OR artifact_input -> 'run_envelope' IS DISTINCT FROM v_envelope
       OR v_observed ->> 'config_hash' IS DISTINCT FROM v_config_hash
       OR v_observed ->> 'semantic_digest' IS DISTINCT FROM v_semantic_digest
    THEN
        RAISE EXCEPTION 'M1 artifact assembly input does not match a completed frozen run'
            USING ERRCODE = '23514';
    END IF;

    IF EXISTS (
        SELECT 1
          FROM pg_catalog.jsonb_array_elements(v_observed -> 'evaluation_scope') AS scope(value)
         WHERE pg_catalog.jsonb_typeof(scope.value) <> 'object'
            OR scope.value ->> 'tier' NOT IN ('T0', 'T1', 'T2', 'T3')
            OR scope.value ->> 'quadrant' NOT IN ('①', '②', '③', '④')
    ) THEN
        RAISE EXCEPTION 'M1 artifact assembly evaluation scope is invalid'
            USING ERRCODE = '23514';
    END IF;

    FOR v_artifact IN
        SELECT value FROM pg_catalog.jsonb_array_elements(artifact_input -> 'evidence_artifacts')
    LOOP
        IF pg_catalog.jsonb_typeof(v_artifact) <> 'object'
           OR (SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(v_artifact)) <> 7
           OR EXISTS (
               SELECT 1 FROM pg_catalog.jsonb_object_keys(v_artifact) AS key_name
               WHERE key_name NOT IN (
                   'evidence_id', 'artifact_id', 'relative_path', 'digest_algorithm',
                   'digest', 'size_bytes', 'content_base64'
               )
           )
           OR v_artifact ->> 'digest_algorithm' <> 'sha256'
        THEN
            RAISE EXCEPTION 'M1 artifact assembly evidence artifact is invalid'
                USING ERRCODE = '23514';
        END IF;
        v_artifact_id := v_artifact ->> 'artifact_id';
        v_evidence_id := v_artifact ->> 'evidence_id';
        v_relative_path := v_artifact ->> 'relative_path';
        v_digest := v_artifact ->> 'digest';
        BEGIN
            v_size := (v_artifact ->> 'size_bytes')::integer;
        EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN
            RAISE EXCEPTION 'M1 artifact assembly evidence size is invalid'
                USING ERRCODE = '23514';
        END;
        IF v_artifact_id IS NULL
           OR v_evidence_id IS NULL
           OR v_relative_path IS NULL
           OR v_relative_path !~ '^[A-Za-z0-9][A-Za-z0-9._/-]*$'
           OR pg_catalog.char_length(v_relative_path) > 1024
           OR v_relative_path ~ '(^|/)\.\.(/|$)'
           OR v_relative_path ~ '//'
           OR v_digest !~ '^[0-9a-f]{64}$'
           OR v_size NOT BETWEEN 1 AND 16777216
           OR v_artifact ->> 'content_base64' !~ '^[A-Za-z0-9+/=]+$'
           OR pg_catalog.char_length(v_artifact ->> 'content_base64') % 4 <> 0
        THEN
            RAISE EXCEPTION 'M1 artifact assembly evidence metadata is invalid'
                USING ERRCODE = '23514';
        END IF;
        BEGIN
            v_artifact_bytes := pg_catalog.decode(v_artifact ->> 'content_base64', 'base64');
        EXCEPTION WHEN data_exception THEN
            RAISE EXCEPTION 'M1 artifact assembly evidence is not base64'
                USING ERRCODE = '23514';
        END;
        IF pg_catalog.octet_length(v_artifact_bytes) <> v_size
           OR pg_catalog.encode(public.digest(v_artifact_bytes, 'sha256'), 'hex') <> v_digest
        THEN
            RAISE EXCEPTION 'M1 artifact assembly evidence bytes do not match metadata'
                USING ERRCODE = '23514';
        END IF;
    END LOOP;

    IF EXISTS (
        SELECT 1
        FROM (
            SELECT value ->> 'artifact_id' AS artifact_id, value ->> 'evidence_id' AS evidence_id
            FROM pg_catalog.jsonb_array_elements(artifact_input -> 'evidence_artifacts')
        ) AS identities
        GROUP BY artifact_id, evidence_id
        HAVING pg_catalog.count(*) <> 1
    ) THEN
        RAISE EXCEPTION 'M1 artifact assembly evidence artifacts are not immutable identities'
            USING ERRCODE = '23514';
    END IF;

    FOR v_record IN
        SELECT value FROM pg_catalog.jsonb_array_elements(artifact_input -> 'public_run_records')
    LOOP
        IF pg_catalog.jsonb_typeof(v_record) <> 'object'
           OR v_record ->> 'schema_version' <> '1.0.0'
           OR v_record ->> 'record_type' <> 'profile'
           OR v_record ->> 'run_id' IS DISTINCT FROM v_run_id::text
           OR v_record ->> 'config_hash' IS DISTINCT FROM v_config_hash
           OR v_record ->> 'semantic_digest' IS DISTINCT FROM v_semantic_digest
           OR v_record -> 'dataset' IS DISTINCT FROM v_observed -> 'dataset'
           OR v_record -> 'evaluation_scope' IS DISTINCT FROM v_observed -> 'evaluation_scope'
           OR pg_catalog.jsonb_typeof(v_record -> 'facts') <> 'array'
           OR pg_catalog.jsonb_array_length(v_record -> 'facts') NOT BETWEEN 1 AND 10000
        THEN
            RAISE EXCEPTION 'M1 artifact assembly public run record is invalid'
                USING ERRCODE = '23514';
        END IF;
        FOR v_fact IN SELECT value FROM pg_catalog.jsonb_array_elements(v_record -> 'facts')
        LOOP
            IF pg_catalog.jsonb_typeof(v_fact) <> 'object'
               OR pg_catalog.jsonb_typeof(v_fact -> 'evidence_refs') <> 'array'
               OR pg_catalog.jsonb_array_length(v_fact -> 'evidence_refs') NOT BETWEEN 1 AND 100
               OR NOT EXISTS (
                   SELECT 1 FROM public.api_citation_paths AS citation
                   WHERE citation.run_id = v_run_id
                     AND citation.fact_id = (v_fact ->> 'fact_id')::uuid
                     AND citation.subject_id = (v_fact ->> 'subject_id')::uuid
                     AND citation.object_id = (v_fact ->> 'object_id')::uuid
                     AND citation.predicate = v_fact ->> 'predicate'
               )
            THEN
                RAISE EXCEPTION 'M1 artifact assembly fact is not an accepted completed fact'
                    USING ERRCODE = '23514';
            END IF;
            FOR v_reference IN
                SELECT value FROM pg_catalog.jsonb_array_elements(v_fact -> 'evidence_refs')
            LOOP
                IF pg_catalog.jsonb_typeof(v_reference) <> 'object'
                   OR NOT EXISTS (
                       SELECT 1
                       FROM pg_catalog.jsonb_array_elements(artifact_input -> 'evidence_artifacts') AS artifact(value)
                       WHERE artifact.value - 'content_base64' = v_reference
                   )
                   OR NOT EXISTS (
                       SELECT 1 FROM public.api_citation_paths AS citation
                       WHERE citation.run_id = v_run_id
                         AND citation.fact_id = (v_fact ->> 'fact_id')::uuid
                         AND citation.evidence_id::text = v_reference ->> 'evidence_id'
                   )
                THEN
                    RAISE EXCEPTION 'M1 artifact assembly fact evidence is not retained'
                        USING ERRCODE = '23514';
                END IF;
            END LOOP;
        END LOOP;
    END LOOP;

    FOR v_evaluation IN
        SELECT value FROM pg_catalog.jsonb_array_elements(artifact_input -> 'public_evaluation_records')
    LOOP
        IF pg_catalog.jsonb_typeof(v_evaluation) <> 'object'
           OR v_evaluation ->> 'schema_version' <> '1.0.0'
           OR v_evaluation ->> 'run_id' IS DISTINCT FROM v_run_id::text
           OR v_evaluation ->> 'config_hash' IS DISTINCT FROM v_config_hash
           OR v_evaluation -> 'dataset' IS DISTINCT FROM v_observed -> 'dataset'
           OR pg_catalog.jsonb_typeof(v_evaluation -> 'metrics') <> 'array'
           OR pg_catalog.jsonb_array_length(v_evaluation -> 'metrics') NOT BETWEEN 1 AND 10000
        THEN
            RAISE EXCEPTION 'M1 artifact assembly evaluation record is invalid'
                USING ERRCODE = '23514';
        END IF;
        FOR v_metric IN SELECT value FROM pg_catalog.jsonb_array_elements(v_evaluation -> 'metrics')
        LOOP
            IF pg_catalog.jsonb_typeof(v_metric) <> 'object'
               OR NOT EXISTS (
                   SELECT 1
                   FROM pg_catalog.jsonb_array_elements(v_observed -> 'evaluation_scope') AS scope(value)
                   WHERE scope.value ->> 'tier' = v_metric ->> 'tier'
                     AND scope.value ->> 'quadrant' = v_metric ->> 'quadrant'
               )
               OR pg_catalog.jsonb_typeof(v_metric -> 'evidence_refs') <> 'array'
               OR pg_catalog.jsonb_typeof(v_metric -> 'artifact_refs') <> 'array'
               OR EXISTS (
                   SELECT 1 FROM pg_catalog.jsonb_array_elements_text(v_metric -> 'evidence_refs') AS evidence(value)
                   WHERE NOT EXISTS (
                       SELECT 1 FROM pg_catalog.jsonb_array_elements(artifact_input -> 'evidence_artifacts') AS artifact(value)
                       WHERE artifact.value ->> 'evidence_id' = evidence.value
                   )
               )
               OR EXISTS (
                   SELECT 1 FROM pg_catalog.jsonb_array_elements_text(v_metric -> 'artifact_refs') AS artifact_ref(value)
                   WHERE NOT EXISTS (
                       SELECT 1 FROM pg_catalog.jsonb_array_elements(artifact_input -> 'evidence_artifacts') AS artifact(value)
                       WHERE artifact.value ->> 'artifact_id' = artifact_ref.value
                   )
               )
            THEN
                RAISE EXCEPTION 'M1 artifact assembly metric is outside its closed scope'
                    USING ERRCODE = '23514';
            END IF;
        END LOOP;
    END LOOP;

    INSERT INTO public.m1_artifact_assembly_inputs (run_id, artifact_input)
    VALUES (v_run_id, artifact_input);
    RETURN pg_catalog.jsonb_build_object('run_id', v_run_id::text, 'status', 'recorded');
END
$function$;

ALTER FUNCTION public.record_m1_artifact_assembly_input(jsonb)
    OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.record_m1_artifact_assembly_input(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.record_m1_artifact_assembly_input(jsonb) TO nodetrust_committer;

CREATE VIEW public.api_m1_artifact_assembly_bundles
WITH (security_barrier = true, security_invoker = false)
AS
SELECT assembly.run_id, assembly.artifact_input
FROM public.m1_artifact_assembly_inputs AS assembly
JOIN public.api_completed_run_envelopes AS completed ON completed.run_id = assembly.run_id;

ALTER VIEW public.api_m1_artifact_assembly_bundles OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_m1_artifact_assembly_bundles FROM PUBLIC;
GRANT SELECT ON public.api_m1_artifact_assembly_bundles TO nodetrust_api;
