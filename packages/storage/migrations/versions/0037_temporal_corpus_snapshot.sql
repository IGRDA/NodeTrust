-- BEH-047: a corpus refresh is a closed, immutable point in retained-document time.
--
-- This deliberately stores a snapshot as membership plus source outcomes, rather than treating
-- a refresh journal on local disk as a database identity.  The SECURITY DEFINER door computes
-- the identifier from canonical JSON and admits exactly one genesis; every later snapshot names
-- an already-closed predecessor.  Immutable triggers make accidental DML impossible even for a
-- bootstrap connection, while the committer receives only the function grant.

CREATE TABLE public.corpus_snapshots (
    snapshot_id text PRIMARY KEY CHECK (snapshot_id ~ '^[0-9a-f]{64}$'),
    predecessor_snapshot_id text REFERENCES public.corpus_snapshots (snapshot_id)
        ON DELETE RESTRICT,
    captured_at timestamp with time zone NOT NULL,
    published_cutoff timestamp with time zone NOT NULL,
    as_of timestamp with time zone NOT NULL,
    manifest_digest text NOT NULL CHECK (manifest_digest ~ '^[0-9a-f]{64}$'),
    config_hash text NOT NULL CHECK (config_hash ~ '^[0-9a-f]{64}$'),
    semantic_digest text NOT NULL UNIQUE CHECK (semantic_digest ~ '^[0-9a-f]{64}$'),
    state text NOT NULL CHECK (state = 'closed'),
    created_at timestamp with time zone NOT NULL DEFAULT pg_catalog.clock_timestamp(),
    CHECK (published_cutoff <= captured_at),
    CHECK (as_of <= captured_at)
);

CREATE TABLE public.corpus_snapshot_document_versions (
    snapshot_id text NOT NULL REFERENCES public.corpus_snapshots (snapshot_id)
        ON DELETE RESTRICT,
    document_version_id uuid NOT NULL REFERENCES public.document_versions (document_version_id)
        ON DELETE RESTRICT,
    PRIMARY KEY (snapshot_id, document_version_id)
);

CREATE TABLE public.corpus_snapshot_source_outcomes (
    snapshot_id text NOT NULL REFERENCES public.corpus_snapshots (snapshot_id)
        ON DELETE RESTRICT,
    source_id uuid NOT NULL REFERENCES public.sources (source_id) ON DELETE RESTRICT,
    status text NOT NULL CHECK (status IN ('completed', 'unavailable', 'partial')),
    request_count integer NOT NULL CHECK (request_count >= 0),
    byte_count bigint NOT NULL CHECK (byte_count >= 0),
    PRIMARY KEY (snapshot_id, source_id)
);

ALTER TABLE public.corpus_snapshots OWNER TO nodetrust_commit_function_owner;
ALTER TABLE public.corpus_snapshot_document_versions OWNER TO nodetrust_commit_function_owner;
ALTER TABLE public.corpus_snapshot_source_outcomes OWNER TO nodetrust_commit_function_owner;

CREATE OR REPLACE FUNCTION public.reject_corpus_snapshot_mutation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog
AS $function$
BEGIN
    RAISE EXCEPTION 'closed corpus snapshots are immutable' USING ERRCODE = '55000';
END
$function$;

CREATE TRIGGER corpus_snapshots_immutable
BEFORE UPDATE OR DELETE ON public.corpus_snapshots
FOR EACH ROW EXECUTE FUNCTION public.reject_corpus_snapshot_mutation();

CREATE TRIGGER corpus_snapshot_document_versions_immutable
BEFORE UPDATE OR DELETE ON public.corpus_snapshot_document_versions
FOR EACH ROW EXECUTE FUNCTION public.reject_corpus_snapshot_mutation();

CREATE TRIGGER corpus_snapshot_source_outcomes_immutable
BEFORE UPDATE OR DELETE ON public.corpus_snapshot_source_outcomes
FOR EACH ROW EXECUTE FUNCTION public.reject_corpus_snapshot_mutation();

-- This is the API's complete snapshot-richness read set.  It deliberately exposes retained
-- provenance rows, not a pre-scored quality value: the public port below is responsible for
-- mechanical counting and labels every result T0/②.
CREATE VIEW public.api_corpus_snapshot_richness_input
WITH (security_barrier = true, security_invoker = false)
AS
SELECT snapshot.snapshot_id,
       snapshot.config_hash,
       snapshot.manifest_digest,
       snapshot.captured_at,
       membership.document_version_id,
       document.source_id,
       fact.fact_id,
       fact.version_no,
       fact.subject_id,
       fact.object_id,
       fact.predicate,
       fact.valid_from,
       fact.date_unknown_reason,
       fact.percentage,
       fact.percentage_unknown_reason,
       fact.status AS fact_status,
       fact.retirement_evidence_id,
       span.evidence_id,
       span.source_id AS evidence_source_id
FROM public.corpus_snapshots AS snapshot
JOIN public.corpus_snapshot_document_versions AS membership
  ON membership.snapshot_id = snapshot.snapshot_id
JOIN public.document_versions AS document_version
  ON document_version.document_version_id = membership.document_version_id
JOIN public.documents AS document ON document.document_id = document_version.document_id
LEFT JOIN public.evidence_spans AS span
  ON span.document_version_id = membership.document_version_id
LEFT JOIN public.fact_evidence AS fact_link ON fact_link.evidence_id = span.evidence_id
LEFT JOIN public.fact_versions AS fact
  ON fact.fact_id = fact_link.fact_id AND fact.version_no = fact_link.version_no;

ALTER VIEW public.api_corpus_snapshot_richness_input OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_corpus_snapshot_richness_input FROM PUBLIC;
GRANT SELECT ON public.api_corpus_snapshot_richness_input TO nodetrust_api;

-- Existing workspace projections gain recorded-time columns here, rather than giving the API
-- role access to their base tables.  World time filters valid periods; belief time filters this
-- retained-record interval in the public read port.
CREATE OR REPLACE VIEW public.api_entity_search
WITH (security_barrier = true, security_invoker = false)
AS
SELECT alias.entity_id, alias.text AS alias_text, alias.alias_type, alias.script, alias.language,
       alias.valid_from, alias.valid_to, alias.evidence_id, entity.type AS entity_type,
       entity.identity_state,
       COALESCE(evidence.record ->> 'jurisdiction', document.record ->> 'jurisdiction') AS jurisdiction,
       COALESCE(evidence.record ->> 'lei', document.record ->> 'lei') AS lei,
       designation.designation_status, document.fetched_at AS recorded_from, NULL::timestamptz AS recorded_to
FROM public.entity_aliases AS alias
JOIN public.entities AS entity ON entity.internal_id = alias.entity_id
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = alias.evidence_id
JOIN public.document_versions AS document ON document.document_version_id = evidence.document_version_id
JOIN public.api_entity_designation AS designation ON designation.entity_id = alias.entity_id;

CREATE OR REPLACE VIEW public.api_entity_properties
WITH (security_barrier = true, security_invoker = false)
AS
SELECT alias.entity_id, 'names'::text AS property_group, alias.alias_type AS property_key,
       alias.text AS property_value, alias.script, alias.language, alias.valid_from, alias.valid_to,
       alias.evidence_id, document.fetched_at AS recorded_from, NULL::timestamptz AS recorded_to
FROM public.entity_aliases AS alias
JOIN public.evidence_spans AS evidence ON evidence.evidence_id = alias.evidence_id
JOIN public.document_versions AS document ON document.document_version_id = evidence.document_version_id;

CREATE OR REPLACE VIEW public.api_entity_neighborhood
WITH (security_barrier = true, security_invoker = false)
AS
SELECT fact.fact_id, fact.version_no, fact.subject_id, fact.object_id, fact.predicate,
       registry.display_label AS predicate_label, registry.category AS predicate_category,
       registry.direction_verb,
       ('percentage_unknown_reason' = ANY (registry.required_qualifiers)) AS carries_share,
       fact.valid_from, fact.valid_to, fact.status, fact.percentage, fact.percentage_unknown_reason,
       fact.qualifiers, evidence.evidence_ids, fact.recorded_from, fact.recorded_to
FROM public.fact_versions AS fact
JOIN public.predicate_registry AS registry ON registry.predicate_id = fact.predicate
JOIN LATERAL (
    SELECT pg_catalog.array_agg(link.evidence_id ORDER BY link.evidence_id) AS evidence_ids
    FROM public.fact_evidence AS link
    WHERE link.fact_id = fact.fact_id AND link.version_no = fact.version_no
) AS evidence ON true
WHERE fact.status IN ('accepted', 'superseded') AND evidence.evidence_ids IS NOT NULL;

CREATE OR REPLACE FUNCTION public.commit_corpus_snapshot(batch jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_predecessor text;
    v_captured_at timestamp with time zone;
    v_published_cutoff timestamp with time zone;
    v_as_of timestamp with time zone;
    v_manifest_digest text;
    v_config_hash text;
    v_document_ids uuid[];
    v_source_outcomes jsonb;
    v_semantic jsonb;
    v_digest text;
    v_existing record;
    v_item jsonb;
BEGIN
    IF pg_catalog.jsonb_typeof(batch) <> 'object'
       OR batch ?| ARRAY[
            'unexpected'
       ]
       OR (SELECT count(*) FROM pg_catalog.jsonb_object_keys(batch)) <> 8
       OR NOT (batch ?& ARRAY[
            'predecessor_snapshot_id', 'captured_at', 'published_cutoff', 'as_of',
            'manifest_digest', 'config_hash', 'document_version_ids', 'source_outcomes'
       ]) THEN
        RAISE EXCEPTION 'corpus snapshot batch must have exactly its closed fields'
            USING ERRCODE = '23514';
    END IF;

    v_predecessor := batch ->> 'predecessor_snapshot_id';
    IF batch -> 'predecessor_snapshot_id' <> 'null'::jsonb
       AND (v_predecessor IS NULL OR v_predecessor !~ '^[0-9a-f]{64}$') THEN
        RAISE EXCEPTION 'corpus snapshot predecessor identity is invalid' USING ERRCODE = '23514';
    END IF;
    v_captured_at := (batch ->> 'captured_at')::timestamp with time zone;
    v_published_cutoff := (batch ->> 'published_cutoff')::timestamp with time zone;
    v_as_of := (batch ->> 'as_of')::timestamp with time zone;
    v_manifest_digest := batch ->> 'manifest_digest';
    v_config_hash := batch ->> 'config_hash';
    IF v_captured_at IS NULL OR v_published_cutoff IS NULL OR v_as_of IS NULL
       OR v_published_cutoff > v_captured_at OR v_as_of > v_captured_at
       OR v_manifest_digest !~ '^[0-9a-f]{64}$' OR v_config_hash !~ '^[0-9a-f]{64}$'
       OR pg_catalog.jsonb_typeof(batch -> 'document_version_ids') <> 'array'
       OR pg_catalog.jsonb_typeof(batch -> 'source_outcomes') <> 'array' THEN
        RAISE EXCEPTION 'corpus snapshot batch is invalid' USING ERRCODE = '23514';
    END IF;

    SELECT pg_catalog.array_agg(value::text::uuid ORDER BY value::text::uuid)
      INTO v_document_ids
      FROM pg_catalog.jsonb_array_elements_text(batch -> 'document_version_ids');
    IF v_document_ids IS NULL OR pg_catalog.cardinality(v_document_ids) = 0
       OR (SELECT count(*) FROM pg_catalog.unnest(v_document_ids))
          <> (SELECT count(DISTINCT item) FROM pg_catalog.unnest(v_document_ids) AS item) THEN
        RAISE EXCEPTION 'corpus snapshot must name unique retained document versions'
            USING ERRCODE = '23514';
    END IF;
    IF (SELECT count(*) FROM public.document_versions WHERE document_version_id = ANY(v_document_ids))
       <> pg_catalog.cardinality(v_document_ids) THEN
        RAISE EXCEPTION 'corpus snapshot names an unknown document version' USING ERRCODE = '23503';
    END IF;

    SELECT pg_catalog.jsonb_agg(item ORDER BY item ->> 'source_id') INTO v_source_outcomes
      FROM pg_catalog.jsonb_array_elements(batch -> 'source_outcomes') AS item;
    IF v_source_outcomes IS NULL
       OR EXISTS (
            SELECT 1
            FROM pg_catalog.jsonb_array_elements(v_source_outcomes) AS item
            WHERE pg_catalog.jsonb_typeof(item) <> 'object'
               OR (SELECT count(*) FROM pg_catalog.jsonb_object_keys(item)) <> 4
               OR NOT (item ?& ARRAY['source_id', 'status', 'request_count', 'byte_count'])
               OR item ->> 'source_id' IS NULL
               OR item ->> 'status' NOT IN ('completed', 'unavailable', 'partial')
               OR pg_catalog.jsonb_typeof(item -> 'request_count') <> 'number'
               OR pg_catalog.jsonb_typeof(item -> 'byte_count') <> 'number'
       ) THEN
        RAISE EXCEPTION 'corpus snapshot source outcomes are invalid' USING ERRCODE = '23514';
    END IF;
    IF (SELECT count(*) FROM pg_catalog.jsonb_array_elements(v_source_outcomes))
       <> (SELECT count(DISTINCT item ->> 'source_id')
             FROM pg_catalog.jsonb_array_elements(v_source_outcomes) AS item)
       OR (SELECT count(*) FROM public.sources
            WHERE source_id::text IN (
                SELECT item ->> 'source_id'
                FROM pg_catalog.jsonb_array_elements(v_source_outcomes) AS item
            )) <> (SELECT count(*) FROM pg_catalog.jsonb_array_elements(v_source_outcomes)) THEN
        RAISE EXCEPTION 'corpus snapshot source outcomes are not a unique retained source set'
            USING ERRCODE = '23503';
    END IF;

    v_semantic := pg_catalog.jsonb_build_object(
        'predecessor_snapshot_id', v_predecessor,
        'captured_at', v_captured_at,
        'published_cutoff', v_published_cutoff,
        'as_of', v_as_of,
        'manifest_digest', v_manifest_digest,
        'config_hash', v_config_hash,
        'document_version_ids', pg_catalog.to_jsonb(v_document_ids),
        'source_outcomes', v_source_outcomes
    );
    v_digest := pg_catalog.encode(
        pg_catalog.sha256(pg_catalog.convert_to(v_semantic::text, 'UTF8')), 'hex'
    );
    SELECT * INTO v_existing FROM public.corpus_snapshots WHERE snapshot_id = v_digest;
    IF FOUND THEN
        IF v_existing.semantic_digest <> v_digest THEN
            RAISE EXCEPTION 'corpus snapshot identity collision' USING ERRCODE = '23514';
        END IF;
        RETURN pg_catalog.jsonb_build_object(
            'status', 'closed', 'snapshot_id', v_digest, 'semantic_digest', v_digest);
    END IF;

    IF v_predecessor IS NULL THEN
        IF EXISTS (SELECT 1 FROM public.corpus_snapshots) THEN
            RAISE EXCEPTION 'a corpus snapshot genesis already exists' USING ERRCODE = '23514';
        END IF;
    ELSE
        SELECT captured_at INTO v_existing FROM public.corpus_snapshots
         WHERE snapshot_id = v_predecessor AND state = 'closed';
        IF NOT FOUND OR v_captured_at <= v_existing.captured_at THEN
            RAISE EXCEPTION 'corpus snapshot predecessor is absent or not earlier' USING ERRCODE = '23514';
        END IF;
    END IF;

    INSERT INTO public.corpus_snapshots(
        snapshot_id, predecessor_snapshot_id, captured_at, published_cutoff, as_of,
        manifest_digest, config_hash, semantic_digest, state
    ) VALUES (
        v_digest, v_predecessor, v_captured_at, v_published_cutoff, v_as_of,
        v_manifest_digest, v_config_hash, v_digest, 'closed'
    );
    INSERT INTO public.corpus_snapshot_document_versions(snapshot_id, document_version_id)
    SELECT v_digest, item FROM pg_catalog.unnest(v_document_ids) AS item;
    FOR v_item IN SELECT value FROM pg_catalog.jsonb_array_elements(v_source_outcomes)
    LOOP
        INSERT INTO public.corpus_snapshot_source_outcomes(
            snapshot_id, source_id, status, request_count, byte_count
        ) VALUES (
            v_digest, (v_item ->> 'source_id')::uuid, v_item ->> 'status',
            (v_item ->> 'request_count')::integer, (v_item ->> 'byte_count')::bigint
        );
    END LOOP;
    RETURN pg_catalog.jsonb_build_object(
        'status', 'closed', 'snapshot_id', v_digest, 'semantic_digest', v_digest);
END
$function$;

ALTER FUNCTION public.commit_corpus_snapshot(jsonb) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON TABLE public.corpus_snapshots, public.corpus_snapshot_document_versions,
    public.corpus_snapshot_source_outcomes FROM PUBLIC;
REVOKE ALL ON FUNCTION public.commit_corpus_snapshot(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.commit_corpus_snapshot(jsonb) TO nodetrust_committer;
