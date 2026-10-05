-- ADR-0061 / DOM-003: GLEIF's missing effective date is an explicit contract unknown.

CREATE OR REPLACE FUNCTION public.assign_gleif_seed_change_op()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
BEGIN
    IF NEW.policy_version = 'gleif-structured-v1'
       AND NEW.extractor_version = 'gleif-json-pointer-v1'
       AND NEW.status = 'accepted'
    THEN
        IF NULLIF(NEW.record ->> 'change_op', '') IS NULL THEN
            NEW.record := NEW.record || pg_catalog.jsonb_build_object('change_op', 'create');
        END IF;
        IF NEW.date_unknown_reason IS DISTINCT FROM 'not_disclosed' THEN
            NEW.date_unknown_reason := 'not_disclosed';
        END IF;
    END IF;
    RETURN NEW;
END
$function$;

UPDATE public.fact_versions
SET date_unknown_reason = 'not_disclosed'
WHERE policy_version = 'gleif-structured-v1'
  AND extractor_version = 'gleif-json-pointer-v1'
  AND status = 'accepted'
  AND date_unknown_reason IS DISTINCT FROM 'not_disclosed';
