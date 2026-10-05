-- OPS-003/T302: bind completed-run recovery to the authoritative migration ledger.

REVOKE ALL ON public.nodetrust_schema_migrations FROM PUBLIC;
GRANT SELECT ON public.nodetrust_schema_migrations TO nodetrust_commit_function_owner;

DO $migration$
DECLARE
    function_definition text;
    previous_check constant text := $old$'0006_completed_run_citation_projection'$old$;
    authoritative_check constant text := $new$COALESCE(
            (
                SELECT pg_catalog.regexp_replace(migration.version, '[.]sql$', '')
                FROM public.nodetrust_schema_migrations AS migration
                ORDER BY migration.version DESC
                LIMIT 1
            ),
            ''
        )$new$;
BEGIN
    SELECT pg_catalog.pg_get_functiondef(
        'public.complete_recovery_checkpoint(jsonb)'::pg_catalog.regprocedure
    ) INTO function_definition;

    IF function_definition IS NULL
       OR pg_catalog.strpos(function_definition, previous_check) = 0
    THEN
        RAISE EXCEPTION 'authoritative recovery migration requires the accepted prior function'
            USING ERRCODE = '55000';
    END IF;

    function_definition := pg_catalog.replace(
        function_definition,
        previous_check,
        authoritative_check
    );
    EXECUTE function_definition;
END
$migration$;

ALTER FUNCTION public.complete_recovery_checkpoint(jsonb)
    OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.complete_recovery_checkpoint(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.complete_recovery_checkpoint(jsonb) TO nodetrust_committer;
