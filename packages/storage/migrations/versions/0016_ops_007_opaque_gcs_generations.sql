-- OPS-007: GCS generation identifiers are opaque provider-assigned values.
--
-- Do not rewrite 0015: deployed databases may already have recorded it. This
-- forward migration changes only its invalid local-sequence assumption.

DO $migration$
DECLARE
    v_definition text;
    v_rewritten text;
BEGIN
    SELECT pg_catalog.pg_get_functiondef(
        'public.complete_recovery_checkpoint(jsonb)'::pg_catalog.regprocedure
    ) INTO v_definition;
    v_rewritten := pg_catalog.replace(
        v_definition,
        $old$OR (recovery_checkpoint #>> '{cloud_publication,manifest_generation}')::bigint
            <> pg_catalog.jsonb_array_length(
                recovery_checkpoint #> '{cloud_publication,content_objects}'
            ) + 1$old$,
        $new$OR (recovery_checkpoint #>> '{cloud_publication,manifest_generation}')::bigint < 1$new$
    );
    IF v_rewritten = v_definition THEN
        RAISE EXCEPTION 'OPS-007 generation gate rewrite did not match its predecessor';
    END IF;
    EXECUTE v_rewritten;
END
$migration$;
