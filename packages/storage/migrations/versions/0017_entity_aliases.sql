-- CTR-002 / INV-105: an entity name is persistent only when backed by retained evidence.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE public.entity_aliases (
    alias_id uuid PRIMARY KEY,
    entity_id uuid NOT NULL REFERENCES public.entities(internal_id) ON DELETE RESTRICT,
    text text NOT NULL CHECK (btrim(text) <> ''),
    script text NOT NULL CHECK (script ~ '^[A-Za-z]{4}$'),
    language text,
    translit_key text,
    translit_ruleset_version text,
    alias_type text NOT NULL CHECK (alias_type IN (
        'legal_name', 'trade_name', 'former_name', 'abbreviation', 'transliteration', 'local_language'
    )),
    valid_from date,
    valid_to date,
    evidence_id uuid NOT NULL REFERENCES public.evidence_spans(evidence_id) ON DELETE RESTRICT,
    CONSTRAINT entity_aliases_valid_period CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_from <= valid_to),
    CONSTRAINT entity_aliases_entity_text_type_valid_from_key
        UNIQUE NULLS NOT DISTINCT (entity_id, text, alias_type, valid_from)
);

CREATE INDEX entity_aliases_entity_id_index ON public.entity_aliases(entity_id);
CREATE INDEX entity_aliases_lower_text_trgm_index
    ON public.entity_aliases USING gin (lower(text) gin_trgm_ops);

ALTER TABLE public.entity_aliases OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.entity_aliases FROM PUBLIC;
REVOKE ALL ON public.entity_aliases FROM nodetrust_api, nodetrust_planner,
    nodetrust_committer, nodetrust_projector;
