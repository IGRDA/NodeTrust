-- EVAL-006's registry (0014) has held zero rows since it was created: `experiment_configs`,
-- `experiment_runs`, `experiment_artifacts` and `experiment_build_logs` are owned by
-- `nodetrust_commit_function_owner` with everything else revoked, and no door was ever cut
-- into them. `packages/storage/src/nodetrust_storage/experiments.py`'s `_PostgresExperimentRegistry`
-- already has the write logic; it just issues raw INSERTs no granted role can execute. This adds
-- the doors that logic calls through, and the read projection the API role serves — the same
-- shape every other accepted record in this schema already has.

CREATE OR REPLACE FUNCTION public.commit_experiment_config(payload jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_config_id text;
    v_existing jsonb;
BEGIN
    IF pg_catalog.jsonb_typeof(payload) <> 'object' THEN
        RAISE EXCEPTION 'experiment config must be a JSON object' USING ERRCODE = '23514';
    END IF;
    v_config_id := payload ->> 'config_id';
    IF v_config_id IS NULL OR v_config_id !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'experiment config_id must be lowercase SHA-256 hex' USING ERRCODE = '23514';
    END IF;
    SELECT content INTO v_existing FROM public.experiment_configs WHERE config_id = v_config_id;
    IF FOUND THEN
        -- Idempotent only for byte-identical resubmission; a config_id naming different
        -- content would silently corrupt every run's attribution to it.
        IF v_existing <> payload THEN
            RAISE EXCEPTION 'experiment config_id is immutable and names different content'
                USING ERRCODE = '23514';
        END IF;
    ELSE
        INSERT INTO public.experiment_configs(config_id, content) VALUES (v_config_id, payload);
    END IF;
    RETURN pg_catalog.jsonb_build_object('config_id', v_config_id);
END
$function$;

CREATE OR REPLACE FUNCTION public.commit_experiment_run(payload jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_run_id uuid;
    v_config_id text;
BEGIN
    IF pg_catalog.jsonb_typeof(payload) <> 'object' THEN
        RAISE EXCEPTION 'experiment run must be a JSON object' USING ERRCODE = '23514';
    END IF;
    BEGIN
        v_run_id := (payload ->> 'run_id')::uuid;
    EXCEPTION WHEN OTHERS THEN
        RAISE EXCEPTION 'experiment run_id must be a UUID' USING ERRCODE = '23514';
    END;
    v_config_id := payload ->> 'config_id';
    IF NOT EXISTS (SELECT 1 FROM public.experiment_configs WHERE config_id = v_config_id) THEN
        RAISE EXCEPTION 'experiment run references an unregistered config' USING ERRCODE = '23503';
    END IF;
    IF EXISTS (SELECT 1 FROM public.experiment_runs WHERE run_id = v_run_id) THEN
        RAISE EXCEPTION 'experiment run lineage is immutable and already recorded'
            USING ERRCODE = '23514';
    END IF;
    INSERT INTO public.experiment_runs(run_id, config_id, content) VALUES (v_run_id, v_config_id, payload);
    RETURN pg_catalog.jsonb_build_object('run_id', v_run_id);
END
$function$;

CREATE OR REPLACE FUNCTION public.commit_experiment_artifact(payload jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_run_id uuid;
    v_stored jsonb;
BEGIN
    IF pg_catalog.jsonb_typeof(payload) <> 'object' THEN
        RAISE EXCEPTION 'experiment artifact must be a JSON object' USING ERRCODE = '23514';
    END IF;
    BEGIN
        v_run_id := (payload ->> 'run_id')::uuid;
    EXCEPTION WHEN OTHERS THEN
        RAISE EXCEPTION 'experiment artifact run_id must be a UUID' USING ERRCODE = '23514';
    END;
    IF NOT EXISTS (SELECT 1 FROM public.experiment_runs WHERE run_id = v_run_id) THEN
        RAISE EXCEPTION 'experiment artifact references an unknown run' USING ERRCODE = '23503';
    END IF;
    v_stored := payload - 'run_id';
    IF EXISTS (
        SELECT 1 FROM public.experiment_artifacts
         WHERE run_id = v_run_id
           AND content ->> 'kind' = v_stored ->> 'kind'
           AND content ->> 'path' = v_stored ->> 'path'
    ) THEN
        RAISE EXCEPTION 'experiment artifact lineage is immutable and already recorded'
            USING ERRCODE = '23514';
    END IF;
    INSERT INTO public.experiment_artifacts(run_id, content) VALUES (v_run_id, v_stored);
    RETURN pg_catalog.jsonb_build_object('run_id', v_run_id);
END
$function$;

CREATE OR REPLACE FUNCTION public.commit_experiment_build_log(payload jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_run_id uuid;
BEGIN
    IF pg_catalog.jsonb_typeof(payload) <> 'object' THEN
        RAISE EXCEPTION 'experiment build log must be a JSON object' USING ERRCODE = '23514';
    END IF;
    BEGIN
        v_run_id := (payload ->> 'run_id')::uuid;
    EXCEPTION WHEN OTHERS THEN
        RAISE EXCEPTION 'experiment build log run_id must be a UUID' USING ERRCODE = '23514';
    END;
    IF NOT EXISTS (SELECT 1 FROM public.experiment_runs WHERE run_id = v_run_id) THEN
        RAISE EXCEPTION 'experiment build log references an unknown run' USING ERRCODE = '23503';
    END IF;
    INSERT INTO public.experiment_build_logs(run_id, content) VALUES (v_run_id, payload - 'run_id');
    RETURN pg_catalog.jsonb_build_object('run_id', v_run_id);
END
$function$;

ALTER FUNCTION public.commit_experiment_config(jsonb) OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION public.commit_experiment_run(jsonb) OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION public.commit_experiment_artifact(jsonb) OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION public.commit_experiment_build_log(jsonb) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.commit_experiment_config(jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.commit_experiment_run(jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.commit_experiment_artifact(jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.commit_experiment_build_log(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.commit_experiment_config(jsonb) TO nodetrust_committer;
GRANT EXECUTE ON FUNCTION public.commit_experiment_run(jsonb) TO nodetrust_committer;
GRANT EXECUTE ON FUNCTION public.commit_experiment_artifact(jsonb) TO nodetrust_committer;
GRANT EXECUTE ON FUNCTION public.commit_experiment_build_log(jsonb) TO nodetrust_committer;

-- Read side: one row per run (joined to its config), one row per artifact (which is where every
-- trace span and every eval-metric result lands — `content->>'kind'` distinguishes them), one
-- row per build log. Newest first, so a listing page needs no client-side sort.
CREATE VIEW public.api_experiment_runs
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    run.run_id,
    run.config_id,
    run.content AS run_content,
    config.content AS config_content
FROM public.experiment_runs AS run
JOIN public.experiment_configs AS config ON config.config_id = run.config_id
ORDER BY (run.content ->> 'started_at') DESC NULLS LAST;

CREATE VIEW public.api_experiment_artifacts
WITH (security_barrier = true, security_invoker = false)
AS
SELECT artifact_id, run_id, content
FROM public.experiment_artifacts
ORDER BY artifact_id;

CREATE VIEW public.api_experiment_build_logs
WITH (security_barrier = true, security_invoker = false)
AS
SELECT build_log_id, run_id, content
FROM public.experiment_build_logs
ORDER BY build_log_id;

ALTER VIEW public.api_experiment_runs OWNER TO nodetrust_commit_function_owner;
ALTER VIEW public.api_experiment_artifacts OWNER TO nodetrust_commit_function_owner;
ALTER VIEW public.api_experiment_build_logs OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_experiment_runs FROM PUBLIC;
REVOKE ALL ON public.api_experiment_artifacts FROM PUBLIC;
REVOKE ALL ON public.api_experiment_build_logs FROM PUBLIC;
GRANT SELECT ON public.api_experiment_runs TO nodetrust_api;
GRANT SELECT ON public.api_experiment_artifacts TO nodetrust_api;
GRANT SELECT ON public.api_experiment_build_logs TO nodetrust_api;
