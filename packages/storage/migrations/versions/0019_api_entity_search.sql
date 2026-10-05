-- CTR-036 / INV-105: API-visible names are evidence-backed aliases only.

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
    alias.evidence_id,
    entity.type AS entity_type,
    entity.identity_state,
    NULL::text AS jurisdiction,
    NULL::text AS lei
FROM public.entity_aliases AS alias
JOIN public.entities AS entity ON entity.internal_id = alias.entity_id
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = alias.evidence_id;

ALTER VIEW public.api_entity_search OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_entity_search FROM PUBLIC;
GRANT SELECT ON public.api_entity_search TO nodetrust_api;
