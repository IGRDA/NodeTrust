-- OPS-003/T068: PostgreSQL contract spine and least-privilege boundary.
--
-- This migration deliberately installs fail-closed commit entry points. T102 owns their
-- mutation semantics; until then every authorized call raises SQLSTATE 0A000.

CREATE EXTENSION IF NOT EXISTS btree_gist;

DO $roles$
DECLARE
    role_name text;
BEGIN
    -- Existing service identities may already have been provisioned with LOGIN by the
    -- deployment bootstrap. Preserve that credential state while reasserting every
    -- capability attribute; a role first created by this migration remains fail-closed.
    FOREACH role_name IN ARRAY ARRAY[
        'nodetrust_api',
        'nodetrust_committer',
        'nodetrust_planner',
        'nodetrust_projector'
    ]
    LOOP
        IF NOT EXISTS (
            SELECT 1
            FROM pg_catalog.pg_roles
            WHERE rolname = role_name
        ) THEN
            EXECUTE pg_catalog.format(
                'CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE '
                'NOREPLICATION NOBYPASSRLS',
                role_name
            );
        END IF;

        EXECUTE pg_catalog.format(
            'ALTER ROLE %I WITH NOSUPERUSER NOCREATEDB NOCREATEROLE '
            'NOREPLICATION NOBYPASSRLS',
            role_name
        );
    END LOOP;

    -- The judge has no deployed database credential, and ownership roles are never
    -- authenticating principals. Reapplying the bootstrap always closes these roles.
    FOREACH role_name IN ARRAY ARRAY[
        'nodetrust_judge',
        'nodetrust_planner_view_owner',
        'nodetrust_commit_function_owner'
    ]
    LOOP
        IF NOT EXISTS (
            SELECT 1
            FROM pg_catalog.pg_roles
            WHERE rolname = role_name
        ) THEN
            EXECUTE pg_catalog.format(
                'CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE '
                'NOREPLICATION NOBYPASSRLS',
                role_name
            );
        END IF;

        EXECUTE pg_catalog.format(
            'ALTER ROLE %I WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE '
            'NOREPLICATION NOBYPASSRLS',
            role_name
        );
    END LOOP;
END
$roles$;

ALTER ROLE nodetrust_planner_view_owner NOINHERIT;
ALTER ROLE nodetrust_commit_function_owner NOINHERIT;
REVOKE nodetrust_planner_view_owner FROM nodetrust_planner;
REVOKE nodetrust_commit_function_owner FROM nodetrust_committer;
REVOKE nodetrust_commit_function_owner FROM nodetrust_projector;

DO $database_privileges$
BEGIN
    EXECUTE pg_catalog.format(
        'REVOKE CREATE, TEMPORARY ON DATABASE %I FROM PUBLIC',
        pg_catalog.current_database()
    );
    EXECUTE pg_catalog.format(
        'REVOKE ALL PRIVILEGES ON DATABASE %I FROM nodetrust_planner',
        pg_catalog.current_database()
    );
    EXECUTE pg_catalog.format(
        'GRANT CONNECT ON DATABASE %I TO nodetrust_planner',
        pg_catalog.current_database()
    );
END
$database_privileges$;

GRANT USAGE ON SCHEMA public TO nodetrust_planner;
GRANT USAGE ON SCHEMA public TO nodetrust_planner_view_owner;

CREATE TABLE sources (
    source_id uuid PRIMARY KEY,
    kind text NOT NULL,
    authority_profile jsonb NOT NULL,
    licence text,
    terms_url text
);

CREATE TABLE documents (
    document_id uuid PRIMARY KEY,
    source_id uuid NOT NULL REFERENCES sources (source_id) ON DELETE RESTRICT,
    url text NOT NULL,
    first_seen_at timestamp with time zone NOT NULL
);

CREATE TABLE document_versions (
    document_version_id uuid PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES documents (document_id) ON DELETE RESTRICT,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    blob_path text NOT NULL,
    fetched_at timestamp with time zone NOT NULL,
    published_at timestamp with time zone,
    retrieval_method text NOT NULL,
    http_status integer,
    UNIQUE (document_id, sha256)
);

CREATE TABLE evidence_spans (
    evidence_id uuid PRIMARY KEY,
    document_version_id uuid NOT NULL
        REFERENCES document_versions (document_version_id) ON DELETE RESTRICT,
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset >= 0),
    quoted_text text NOT NULL CHECK (quoted_text ~ '\S'),
    original_language text,
    original_script text,
    translated_text text,
    translation_provenance jsonb,
    entailment jsonb NOT NULL,
    independence_group text,
    derives_from_evidence_id uuid
        REFERENCES evidence_spans (evidence_id) ON DELETE RESTRICT,
    CONSTRAINT span_order CHECK (end_offset > start_offset),
    CONSTRAINT translation_provenance_required CHECK (
        (
            translated_text IS NULL
            AND translation_provenance IS NULL
        )
        OR (
            translated_text IS NOT NULL
            AND original_language IS NOT NULL
            AND original_script IS NOT NULL
            AND quoted_text IS NOT NULL
            AND translation_provenance IS NOT NULL
            AND pg_catalog.jsonb_typeof(translation_provenance) = 'object'
        )
    )
);

CREATE TABLE entities (
    internal_id uuid PRIMARY KEY,
    type text NOT NULL,
    identity_state text NOT NULL
        CHECK (identity_state IN ('resolved', 'candidate', 'placeholder')),
    created_from timestamp with time zone NOT NULL,
    created_to timestamp with time zone
);

CREATE TABLE research_runs (
    run_id uuid PRIMARY KEY,
    planner_principal name NOT NULL,
    status text NOT NULL,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    run_config_id uuid
);

CREATE TABLE claims (
    claim_id uuid PRIMARY KEY,
    subject_ref jsonb NOT NULL,
    predicate text NOT NULL,
    object_ref jsonb NOT NULL,
    qualifiers jsonb NOT NULL DEFAULT '{}'::jsonb,
    run_id uuid NOT NULL REFERENCES research_runs (run_id) ON DELETE RESTRICT,
    extractor_provider text NOT NULL,
    extractor_version text NOT NULL,
    extractor_model text NOT NULL,
    prompt_version text,
    semantic_digest text NOT NULL CHECK (semantic_digest ~ '^[0-9a-f]{64}$'),
    planner_principal name NOT NULL
);

CREATE TABLE claim_evidence (
    claim_id uuid NOT NULL REFERENCES claims (claim_id) ON DELETE RESTRICT,
    evidence_id uuid NOT NULL REFERENCES evidence_spans (evidence_id) ON DELETE RESTRICT,
    PRIMARY KEY (claim_id, evidence_id)
);

CREATE TABLE decision_events (
    decision_id uuid PRIMARY KEY,
    claim_id uuid NOT NULL REFERENCES claims (claim_id) ON DELETE RESTRICT,
    outcome text NOT NULL CHECK (outcome IN ('accept', 'reject', 'abstain', 'follow_up')),
    reason_code text NOT NULL,
    policy_version text NOT NULL,
    decided_at timestamp with time zone NOT NULL,
    adjudicator_model jsonb NOT NULL
);

CREATE TABLE fact_versions (
    fact_id uuid NOT NULL,
    version_no integer NOT NULL CHECK (version_no >= 1),
    subject_id uuid NOT NULL REFERENCES entities (internal_id) ON DELETE RESTRICT,
    predicate text NOT NULL,
    object_id uuid NOT NULL REFERENCES entities (internal_id) ON DELETE RESTRICT,
    qualifiers jsonb NOT NULL DEFAULT '{}'::jsonb,
    valid_from date,
    valid_to date,
    date_unknown_reason text,
    recorded_from timestamp with time zone NOT NULL,
    recorded_to timestamp with time zone,
    status text NOT NULL CHECK (status IN ('accepted', 'retired', 'superseded')),
    percentage numeric,
    percentage_unknown_reason text,
    currency text,
    retirement_evidence_id uuid
        REFERENCES evidence_spans (evidence_id) ON DELETE RESTRICT,
    policy_version text NOT NULL,
    extractor_version text NOT NULL,
    taxonomy_version text NOT NULL,
    run_id uuid REFERENCES research_runs (run_id) ON DELETE RESTRICT,
    semantic_artifact_digest text,
    semantic_claim_key text,
    CONSTRAINT fact_versions_identity UNIQUE (fact_id, version_no),
    CONSTRAINT valid_period CHECK (valid_to IS NULL OR valid_to >= valid_from),
    CONSTRAINT recorded_period CHECK (
        recorded_to IS NULL OR recorded_to >= recorded_from
    ),
    CONSTRAINT pct_range CHECK (
        percentage IS NULL OR (percentage >= 0 AND percentage <= 100)
    ),
    CONSTRAINT pct_unknown CHECK (
        percentage IS NOT NULL OR percentage_unknown_reason IS NOT NULL
    ),
    CONSTRAINT date_unknown CHECK (
        valid_from IS NOT NULL OR date_unknown_reason IS NOT NULL
    ),
    CONSTRAINT currency_iso CHECK (currency IS NULL OR currency ~ '^[A-Z]{3}$'),
    CONSTRAINT retire_evidence CHECK (
        status <> 'retired' OR retirement_evidence_id IS NOT NULL
    ),
    CONSTRAINT replay_identity UNIQUE (semantic_artifact_digest, semantic_claim_key),
    CONSTRAINT no_overlapping_belief EXCLUDE USING gist (
        fact_id WITH =,
        tstzrange(
            recorded_from,
            COALESCE(recorded_to, 'infinity'::timestamp with time zone),
            '[)'
        ) WITH &&
    )
);

CREATE TABLE fact_evidence (
    fact_id uuid NOT NULL,
    version_no integer NOT NULL,
    evidence_id uuid NOT NULL,
    PRIMARY KEY (fact_id, version_no, evidence_id),
    CONSTRAINT fact_evidence_fact_version_fk
        FOREIGN KEY (fact_id, version_no)
        REFERENCES fact_versions (fact_id, version_no)
        ON DELETE RESTRICT,
    CONSTRAINT fact_evidence_evidence_span_fk
        FOREIGN KEY (evidence_id)
        REFERENCES evidence_spans (evidence_id)
        ON DELETE RESTRICT
);

CREATE TABLE outbox_events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    aggregate_type text NOT NULL,
    aggregate_id uuid NOT NULL,
    event_type text NOT NULL,
    payload jsonb NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    projected_at timestamp with time zone
);

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON entities, claims, fact_versions, research_runs FROM
    nodetrust_api,
    nodetrust_committer,
    nodetrust_judge,
    nodetrust_planner,
    nodetrust_projector;

ALTER TABLE research_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE research_runs FORCE ROW LEVEL SECURITY;
CREATE POLICY planner_run_scope ON research_runs
    FOR SELECT
    TO nodetrust_planner_view_owner
    USING (planner_principal = SESSION_USER);

ALTER TABLE claims ENABLE ROW LEVEL SECURITY;
ALTER TABLE claims FORCE ROW LEVEL SECURITY;
CREATE POLICY planner_claim_scope ON claims
    FOR SELECT
    TO nodetrust_planner_view_owner
    USING (
        planner_principal = SESSION_USER
        AND subject_ref ->> 'kind' = 'resolved'
        AND NULLIF(subject_ref ->> 'entity_id', '') IS NOT NULL
    );

GRANT SELECT ON research_runs, claims TO nodetrust_planner_view_owner;

CREATE VIEW planner_claim_status
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    claim_id,
    run_id,
    subject_ref ->> 'entity_id' AS entity_id,
    predicate
FROM claims;

CREATE VIEW planner_run_status
WITH (security_barrier = true, security_invoker = false)
AS
SELECT
    run_id,
    status,
    started_at,
    completed_at
FROM research_runs;

ALTER VIEW planner_claim_status OWNER TO nodetrust_planner_view_owner;
ALTER VIEW planner_run_status OWNER TO nodetrust_planner_view_owner;
REVOKE ALL ON planner_claim_status, planner_run_status FROM PUBLIC;
GRANT SELECT ON planner_claim_status, planner_run_status TO nodetrust_planner;

GRANT SELECT ON outbox_events TO nodetrust_projector;

CREATE FUNCTION commit_claimset(commit_batch jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
BEGIN
    RAISE EXCEPTION 'commit_claimset is unavailable until T102'
        USING ERRCODE = '0A000';
END
$function$;

CREATE FUNCTION retire_fact(target_fact_id uuid, evidence jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
BEGIN
    RAISE EXCEPTION 'retire_fact is unavailable until T102'
        USING ERRCODE = '0A000';
END
$function$;

CREATE FUNCTION resolve_entity(left_id uuid, right_id uuid, decision jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
BEGIN
    RAISE EXCEPTION 'resolve_entity is unavailable until T102'
        USING ERRCODE = '0A000';
END
$function$;

CREATE FUNCTION record_follow_up(decision jsonb, task jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
BEGIN
    RAISE EXCEPTION 'record_follow_up is unavailable until T102'
        USING ERRCODE = '0A000';
END
$function$;

CREATE FUNCTION mark_projected(event_id bigint)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
BEGIN
    RAISE EXCEPTION 'mark_projected is unavailable until T102'
        USING ERRCODE = '0A000';
END
$function$;

ALTER FUNCTION commit_claimset(jsonb) OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION retire_fact(uuid, jsonb) OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION resolve_entity(uuid, uuid, jsonb) OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION record_follow_up(jsonb, jsonb) OWNER TO nodetrust_commit_function_owner;
ALTER FUNCTION mark_projected(bigint) OWNER TO nodetrust_commit_function_owner;

REVOKE ALL ON FUNCTION commit_claimset(jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION retire_fact(uuid, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION resolve_entity(uuid, uuid, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION record_follow_up(jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION mark_projected(bigint) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION commit_claimset(jsonb) TO nodetrust_committer;
GRANT EXECUTE ON FUNCTION retire_fact(uuid, jsonb) TO nodetrust_committer;
GRANT EXECUTE ON FUNCTION resolve_entity(uuid, uuid, jsonb) TO nodetrust_committer;
GRANT EXECUTE ON FUNCTION record_follow_up(jsonb, jsonb) TO nodetrust_committer;
GRANT EXECUTE ON FUNCTION mark_projected(bigint) TO nodetrust_projector;
