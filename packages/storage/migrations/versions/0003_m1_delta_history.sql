-- BEH-004 / BEH-005: append-only correction history and auditable absence reads.

CREATE TABLE public.absence_observations (
    observation_id uuid PRIMARY KEY,
    prior_fact_id uuid NOT NULL,
    entity_id uuid NOT NULL REFERENCES public.entities (internal_id) ON DELETE RESTRICT,
    predicate text NOT NULL CHECK (predicate <> ''),
    observed_at timestamp with time zone NOT NULL,
    source_id uuid NOT NULL REFERENCES public.sources (source_id) ON DELETE RESTRICT,
    document_version_id uuid NOT NULL
        REFERENCES public.document_versions (document_version_id) ON DELETE RESTRICT,
    coverage text NOT NULL CHECK (coverage <> ''),
    note text NOT NULL CHECK (note <> ''),
    follow_up_task_id uuid
        REFERENCES public.research_tasks (task_id) ON DELETE RESTRICT
);

CREATE INDEX absence_observations_prior_fact_history
    ON public.absence_observations (prior_fact_id, observed_at, observation_id);

CREATE FUNCTION public.require_retained_prior_fact()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog
AS $function$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM public.fact_versions
        WHERE fact_id = NEW.prior_fact_id
          AND subject_id = NEW.entity_id
          AND predicate = NEW.predicate
    ) THEN
        RAISE EXCEPTION 'absence observation requires its matching retained prior fact'
            USING ERRCODE = '23503';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM public.document_versions
        WHERE document_version_id = NEW.document_version_id
          AND source_id = NEW.source_id
    ) THEN
        RAISE EXCEPTION 'absence observation document/source lineage is inconsistent'
            USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END
$function$;

CREATE CONSTRAINT TRIGGER absence_observation_retained_fact
    AFTER INSERT ON public.absence_observations
    DEFERRABLE INITIALLY IMMEDIATE
    FOR EACH ROW
    EXECUTE FUNCTION public.require_retained_prior_fact();

CREATE FUNCTION public.reject_absence_observation_mutation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog
AS $function$
BEGIN
    RAISE EXCEPTION 'absence observations are append-only'
        USING ERRCODE = '55000';
END
$function$;

CREATE TRIGGER absence_observations_are_append_only
    BEFORE UPDATE OR DELETE ON public.absence_observations
    FOR EACH ROW
    EXECUTE FUNCTION public.reject_absence_observation_mutation();

CREATE FUNCTION public.close_superseded_belief_period()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog
AS $function$
DECLARE
    prior_version public.fact_versions%ROWTYPE;
BEGIN
    IF NEW.record ->> 'change_op' IS DISTINCT FROM 'supersede' THEN
        RETURN NEW;
    END IF;

    IF NEW.status <> 'accepted' OR NEW.recorded_to IS NOT NULL THEN
        RAISE EXCEPTION 'a superseding version must open as the current accepted belief'
            USING ERRCODE = '23514';
    END IF;

    SELECT * INTO prior_version
    FROM public.fact_versions
    WHERE fact_id = NEW.fact_id
      AND recorded_to IS NULL
      AND status = 'accepted'
    ORDER BY version_no DESC
    LIMIT 1
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'superseding fact requires a current retained belief'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.version_no <> prior_version.version_no + 1 THEN
        RAISE EXCEPTION 'superseding fact version must follow the current version'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.recorded_from <= prior_version.recorded_from THEN
        RAISE EXCEPTION 'superseding belief must open after the current belief'
            USING ERRCODE = '23P01';
    END IF;

    UPDATE public.fact_versions
    SET recorded_to = NEW.recorded_from,
        status = 'superseded'
    WHERE fact_id = prior_version.fact_id
      AND version_no = prior_version.version_no;

    RETURN NEW;
END
$function$;

CREATE TRIGGER close_superseded_belief_period
    BEFORE INSERT ON public.fact_versions
    FOR EACH ROW
    EXECUTE FUNCTION public.close_superseded_belief_period();

ALTER TABLE public.absence_observations OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION public.require_retained_prior_fact()
    OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION public.reject_absence_observation_mutation()
    OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION public.close_superseded_belief_period()
    OWNER TO nodetrust_commit_function_owner;

REVOKE ALL ON public.absence_observations FROM PUBLIC;
REVOKE ALL ON FUNCTION public.require_retained_prior_fact() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.reject_absence_observation_mutation() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.close_superseded_belief_period() FROM PUBLIC;
GRANT SELECT ON public.fact_versions, public.fact_evidence,
    public.absence_observations TO nodetrust_api;
