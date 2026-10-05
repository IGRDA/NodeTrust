-- DOM-003: the search projection needs a belief clock, or `belief_as_of` cannot be honoured.
--
-- `api_entity_search` exposed `valid_from`/`valid_to` (world time) but no belief columns, so any
-- read passing `belief_as_of` failed with `column "recorded_from" does not exist`. The temporal
-- selector was reachable in the signature and unusable in practice.
--
-- `entity_aliases` has no belief columns of its own, and inventing them would mean a schema
-- change plus a backfill with no source of truth. There is already a truthful answer available:
-- we came to believe a name at the moment we retained the document that stated it. That is the
-- document version's `fetched_at`, reached through the alias's own evidence — the same evidence
-- INV-105 already requires every alias to carry.
--
-- `recorded_to` is NULL because an alias is never superseded in the current model; when alias
-- retirement exists, this is the one place that has to change.

DROP VIEW IF EXISTS public.api_entity_search;
CREATE VIEW public.api_entity_search
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    alias.entity_id,
    alias.text AS alias_text,
    alias.alias_type,
    alias.script,
    alias.language,
    alias.valid_from,
    alias.valid_to,
    document.fetched_at AS recorded_from,
    NULL::timestamptz AS recorded_to,
    alias.evidence_id,
    entity.type AS entity_type,
    entity.identity_state,
    COALESCE(evidence.record ->> 'jurisdiction', document.record ->> 'jurisdiction') AS jurisdiction,
    COALESCE(evidence.record ->> 'lei', document.record ->> 'lei') AS lei,
    designation.designation_status
FROM public.entity_aliases AS alias
JOIN public.entities AS entity ON entity.internal_id = alias.entity_id
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = alias.evidence_id
JOIN public.document_versions AS document ON document.document_version_id = evidence.document_version_id
JOIN public.api_entity_designation AS designation ON designation.entity_id = alias.entity_id;

ALTER VIEW public.api_entity_search OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_search FROM PUBLIC;
GRANT SELECT ON public.api_entity_search TO nodetrust_api;
