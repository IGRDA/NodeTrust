-- The Committer links a research claim to the investigation's target entity only when a name in
-- the claim is one of that entity's recorded names. It needs those names and nothing else: a
-- read of one entity's alias texts, not the alias table.
CREATE OR REPLACE FUNCTION public.entity_names(p_entity_id uuid)
RETURNS text[]
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
    SELECT COALESCE(pg_catalog.array_agg(DISTINCT alias.text), ARRAY[]::text[])
    FROM public.entity_aliases AS alias
    WHERE alias.entity_id = p_entity_id
$function$;

ALTER FUNCTION public.entity_names(uuid) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.entity_names(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.entity_names(uuid) TO nodetrust_committer;
