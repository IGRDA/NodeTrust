-- The Committer adjudicates a research claim as a new fact, but the same relationship may already
-- be known: accepted and current (re-verify it instead of inserting a duplicate), or undone, whose
-- closed versions stay for audit (the new belief is the next version). It needs one fact's version
-- state and nothing else: a read of that fact, not the fact table.
CREATE OR REPLACE FUNCTION public.fact_state(p_fact_id uuid)
RETURNS jsonb
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
    SELECT CASE WHEN pg_catalog.count(*) = 0 THEN NULL ELSE pg_catalog.jsonb_build_object(
        'max_version', pg_catalog.max(version.version_no),
        'current', (
            SELECT current_version.record
            FROM public.fact_versions AS current_version
            WHERE current_version.fact_id = p_fact_id
              AND current_version.recorded_to IS NULL
              AND current_version.status = 'accepted'
            ORDER BY current_version.version_no DESC
            LIMIT 1
        )
    ) END
    FROM public.fact_versions AS version
    WHERE version.fact_id = p_fact_id
$function$;

ALTER FUNCTION public.fact_state(uuid) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.fact_state(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.fact_state(uuid) TO nodetrust_committer;
