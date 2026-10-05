-- ADR-0061 / BEH-039: deterministic register facts are creations, not incomplete workflow facts.
--
-- GLEIF's structured source path does not use an adjudication run, but API read models still
-- require every accepted fact to express its lifecycle operation.  Normalize that mechanical
-- source fact at the database boundary, including records committed before this migration.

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
       AND NULLIF(NEW.record ->> 'change_op', '') IS NULL
    THEN
        NEW.record := NEW.record || pg_catalog.jsonb_build_object('change_op', 'create');
    END IF;
    RETURN NEW;
END
$function$;

ALTER FUNCTION public.assign_gleif_seed_change_op() OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.assign_gleif_seed_change_op() FROM PUBLIC;

CREATE TRIGGER fact_versions_gleif_seed_change_op
BEFORE INSERT OR UPDATE OF policy_version, extractor_version, status, record
ON public.fact_versions
FOR EACH ROW EXECUTE FUNCTION public.assign_gleif_seed_change_op();

UPDATE public.fact_versions
SET record = record || pg_catalog.jsonb_build_object('change_op', 'create')
WHERE policy_version = 'gleif-structured-v1'
  AND extractor_version = 'gleif-json-pointer-v1'
  AND status = 'accepted'
  AND NULLIF(record ->> 'change_op', '') IS NULL;
