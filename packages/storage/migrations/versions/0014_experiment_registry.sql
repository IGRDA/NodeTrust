-- EVAL-006: durable immutable experiment lineage outside accepted-fact tables.

CREATE TABLE public.experiment_configs (
    config_id text PRIMARY KEY CHECK (config_id ~ '^[0-9a-f]{64}$'),
    content jsonb NOT NULL
);

CREATE TABLE public.experiment_runs (
    run_id uuid PRIMARY KEY,
    config_id text NOT NULL REFERENCES public.experiment_configs (config_id) ON DELETE RESTRICT,
    content jsonb NOT NULL
);

CREATE TABLE public.experiment_artifacts (
    artifact_id bigserial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES public.experiment_runs (run_id) ON DELETE RESTRICT,
    content jsonb NOT NULL
);

CREATE UNIQUE INDEX experiment_artifacts_run_kind_path_key
    ON public.experiment_artifacts (run_id, (content ->> 'kind'), (content ->> 'path'));

CREATE TABLE public.experiment_build_logs (
    build_log_id bigserial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES public.experiment_runs (run_id) ON DELETE RESTRICT,
    content jsonb NOT NULL
);

ALTER TABLE public.experiment_configs OWNER TO nodetrust_commit_function_owner;
ALTER TABLE public.experiment_runs OWNER TO nodetrust_commit_function_owner;
ALTER TABLE public.experiment_artifacts OWNER TO nodetrust_commit_function_owner;
ALTER TABLE public.experiment_build_logs OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.experiment_configs, public.experiment_runs,
    public.experiment_artifacts, public.experiment_build_logs FROM PUBLIC;
