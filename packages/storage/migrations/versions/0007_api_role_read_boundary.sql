-- DB-002/T298: make the accepted API views the role's complete read boundary.

CREATE VIEW public.api_absence_observations
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    observation_id,
    prior_fact_id,
    entity_id,
    predicate,
    observed_at,
    source_id,
    document_version_id,
    coverage,
    note,
    follow_up_task_id
FROM public.absence_observations;

ALTER VIEW public.api_absence_observations OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_absence_observations FROM PUBLIC;

REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM nodetrust_api;

GRANT USAGE ON SCHEMA public TO nodetrust_api;
GRANT SELECT ON
    public.api_absence_observations,
    public.api_fact_versions,
    public.api_citation_paths,
    public.api_completed_run_envelopes,
    public.api_entity_source_coverage,
    public.api_eligible_sources,
    public.api_entity_run_coverage,
    public.api_run_status
TO nodetrust_api;

DO $database_privileges$
BEGIN
    EXECUTE pg_catalog.format(
        'REVOKE CREATE, TEMPORARY ON DATABASE %I FROM nodetrust_api',
        pg_catalog.current_database()
    );
END
$database_privileges$;

REVOKE EXECUTE ON FUNCTION public.commit_claimset(jsonb) FROM nodetrust_api;
REVOKE EXECUTE ON FUNCTION public.retire_fact(uuid, jsonb) FROM nodetrust_api;
REVOKE EXECUTE ON FUNCTION public.resolve_entity(uuid, uuid, jsonb) FROM nodetrust_api;
REVOKE EXECUTE ON FUNCTION public.record_follow_up(jsonb, jsonb) FROM nodetrust_api;
REVOKE EXECUTE ON FUNCTION public.mark_projected(bigint) FROM nodetrust_api;
