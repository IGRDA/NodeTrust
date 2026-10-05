-- Search shows each entity's names from the latest retained snapshot, so a register refresh
-- supersedes the names it no longer states. That rule is per document, not per entity: a trade
-- name evidenced by the owner's own website must not be hidden because the GLEIF record was
-- fetched later, and a later web page must not hide the register's legal name. Expose the
-- document identity so the read can compare snapshots of the same document only.
CREATE OR REPLACE VIEW public.api_entity_search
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
    designation.designation_status,
    document.document_id
FROM public.entity_aliases AS alias
JOIN public.entities AS entity ON entity.internal_id = alias.entity_id
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = alias.evidence_id
JOIN public.document_versions AS document ON document.document_version_id = evidence.document_version_id
JOIN public.api_entity_designation AS designation ON designation.entity_id = alias.entity_id;

ALTER VIEW public.api_entity_search OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_search FROM PUBLIC;
GRANT SELECT ON public.api_entity_search TO nodetrust_api;
