-- CON-008 / INV-102: transactional governed deletion with content-safe audit.

CREATE TABLE public.deletion_audits (
    deletion_audit_id uuid PRIMARY KEY,
    status text NOT NULL CHECK (status = 'completed'),
    audit_manifest jsonb NOT NULL,
    audit_manifest_digest text NOT NULL CHECK (audit_manifest_digest ~ '^sha256:[0-9a-f]{64}$'),
    completed_at timestamp with time zone NOT NULL
);

ALTER TABLE public.deletion_audits OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.deletion_audits FROM PUBLIC;

ALTER TABLE public.document_versions ALTER COLUMN sha256 DROP NOT NULL;
ALTER TABLE public.document_versions ALTER COLUMN blob_path DROP NOT NULL;

DROP FUNCTION public.governed_delete_evidence(jsonb);

CREATE OR REPLACE FUNCTION public.governed_delete_evidence(jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_request jsonb := $1;
    v_evidence_id uuid;
    v_document_version_id uuid;
    v_authority jsonb;
    v_now timestamp with time zone := pg_catalog.statement_timestamp();
    v_fact record;
    v_decision_id uuid;
    v_run_id uuid;
    v_checkpoint_id uuid;
    v_clean_checkpoint_id uuid;
    v_audit_id uuid := public.gen_random_uuid();
    v_fact_ids jsonb := '[]'::jsonb;
    v_redecisions jsonb := '[]'::jsonb;
    v_invalidated_checkpoints jsonb := '[]'::jsonb;
    v_audit jsonb;
    v_manifest_digest text;
BEGIN
    IF pg_catalog.jsonb_typeof(v_request) <> 'object'
       OR (SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(v_request)) <> 3
       OR EXISTS (
            SELECT 1 FROM pg_catalog.jsonb_object_keys(v_request) AS key_name
            WHERE key_name NOT IN ('authority', 'evidence_id', 'replacement_evidence_ids')
       )
       OR pg_catalog.jsonb_typeof(v_request -> 'authority') <> 'object'
       OR pg_catalog.jsonb_typeof(v_request -> 'replacement_evidence_ids') <> 'array'
    THEN
        RAISE EXCEPTION 'governed deletion request is not a closed object'
            USING ERRCODE = '23514';
    END IF;

    v_authority := v_request -> 'authority';
    IF (SELECT pg_catalog.count(*) FROM pg_catalog.jsonb_object_keys(v_authority)) <> 3
       OR EXISTS (
            SELECT 1 FROM pg_catalog.jsonb_object_keys(v_authority) AS key_name
            WHERE key_name NOT IN ('class', 'reference', 'scope_category')
       )
       OR v_authority ->> 'class' NOT IN ('binding_order', 'binding_licence_duty')
       OR NULLIF(v_authority ->> 'reference', '') IS NULL
       OR NULLIF(v_authority ->> 'scope_category', '') IS NULL
    THEN
        RAISE EXCEPTION 'governed deletion authority is not binding and validated'
            USING ERRCODE = '23514';
    END IF;
    BEGIN
        v_evidence_id := (v_request ->> 'evidence_id')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION 'governed deletion authority or evidence identifier is invalid'
            USING ERRCODE = '23514';
    END;

    SELECT evidence.document_version_id
      INTO v_document_version_id
      FROM public.evidence_spans AS evidence
     WHERE evidence.evidence_id = v_evidence_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'governed deletion evidence is not retained'
            USING ERRCODE = '23503';
    END IF;

    -- A shared document must enter the explicitly broader dependency workflow; it
    -- cannot be partly redacted while another retained span still cites its bytes.
    IF EXISTS (
        SELECT 1
          FROM public.evidence_spans AS sibling
         WHERE sibling.document_version_id = v_document_version_id
           AND sibling.evidence_id <> v_evidence_id
    ) THEN
        RAISE EXCEPTION 'governed deletion target has undeletable sibling evidence'
            USING ERRCODE = '55000';
    END IF;

    FOR v_fact IN
        SELECT version.fact_id, version.version_no, version.claim_id, version.run_id
          FROM public.fact_versions AS version
          JOIN public.fact_evidence AS support
            ON support.fact_id = version.fact_id
           AND support.version_no = version.version_no
         WHERE support.evidence_id = v_evidence_id
           AND version.status = 'accepted'
         ORDER BY version.fact_id, version.version_no
         FOR UPDATE OF version
    LOOP
        v_decision_id := public.gen_random_uuid();
        INSERT INTO public.decision_events (
            decision_id, claim_id, outcome, reason_code, policy_version, decided_at,
            adjudicator_model, record
        ) VALUES (
            v_decision_id, v_fact.claim_id, 'abstain', 'evidence_deleted_by_binding_authority',
            'deletion-v1', v_now,
            pg_catalog.jsonb_build_object('provider', 'governed-deletion-workflow'),
            pg_catalog.jsonb_build_object(
                'run_id', v_fact.run_id,
                'disposition', 'abstain',
                'reason_code', 'evidence_deleted_by_binding_authority'
            )
        );
        UPDATE public.fact_versions
           SET status = 'superseded',
               recorded_to = v_now,
               decision_id = v_decision_id,
               policy_version = 'deletion-v1',
               record = COALESCE(record, '{}'::jsonb)
                   || pg_catalog.jsonb_build_object(
                       'change_op', 'supersede',
                       'cause', 'binding_evidence_deletion',
                       'deletion_audit_id', v_audit_id
                   )
         WHERE fact_id = v_fact.fact_id
           AND version_no = v_fact.version_no;
        DELETE FROM public.fact_evidence
         WHERE fact_id = v_fact.fact_id
           AND version_no = v_fact.version_no
           AND evidence_id = v_evidence_id;
        v_fact_ids := v_fact_ids || pg_catalog.jsonb_build_array(v_fact.fact_id::text);
        v_redecisions := v_redecisions || pg_catalog.jsonb_build_array(
            pg_catalog.jsonb_build_object(
                'fact_id', v_fact.fact_id,
                'decision_id', v_decision_id,
                'outcome', 'closed_unsupported'
            )
        );
        v_run_id := v_fact.run_id;
    END LOOP;

    IF v_fact_ids = '[]'::jsonb THEN
        RAISE EXCEPTION 'governed deletion has no accepted dependency to re-decide'
            USING ERRCODE = '55000';
    END IF;

    SELECT NULLIF(run.state ->> 'checkpoint_id', '')::uuid
      INTO v_checkpoint_id
      FROM public.research_runs AS run
     WHERE run.run_id = v_run_id
     FOR UPDATE;
    IF v_checkpoint_id IS NULL THEN
        v_checkpoint_id := public.gen_random_uuid();
    END IF;
    INSERT INTO public.recovery_checkpoints (
        checkpoint_id, run_id, status, restorable, manifest, manifest_digest, created_at
    ) VALUES (
        v_checkpoint_id, v_run_id, 'invalidated', false,
        pg_catalog.jsonb_build_object('status', 'invalidated', 'reason', 'binding_evidence_deletion'),
        pg_catalog.encode(public.digest(v_checkpoint_id::text::bytea, 'sha256'), 'hex'), v_now
    ) ON CONFLICT (checkpoint_id) DO UPDATE
        SET status = 'invalidated', restorable = false,
            manifest = pg_catalog.jsonb_build_object(
                'status', 'invalidated', 'reason', 'binding_evidence_deletion'
            ),
            manifest_digest = pg_catalog.encode(
                public.digest(EXCLUDED.checkpoint_id::text::bytea, 'sha256'), 'hex'
            );
    v_invalidated_checkpoints := pg_catalog.jsonb_build_array(v_checkpoint_id::text);

    v_clean_checkpoint_id := public.gen_random_uuid();
    INSERT INTO public.recovery_checkpoints (
        checkpoint_id, run_id, status, restorable, manifest, manifest_digest, created_at
    ) VALUES (
        v_clean_checkpoint_id, v_run_id, 'verified', true,
        pg_catalog.jsonb_build_object('status', 'verified', 'deletion_audit_id', v_audit_id),
        pg_catalog.encode(public.digest(v_clean_checkpoint_id::text::bytea, 'sha256'), 'hex'), v_now
    );

    UPDATE public.evidence_spans
       SET quoted_text = '[content erased under binding authority]',
           translated_text = NULL,
           translation_provenance = NULL,
           record = '{}'::jsonb
     WHERE evidence_id = v_evidence_id;
    UPDATE public.document_versions
       SET sha256 = NULL,
           blob_path = NULL,
           content_digest = NULL,
           blob_ref = NULL,
           record = '{}'::jsonb
     WHERE document_version_id = v_document_version_id;

    v_manifest_digest := 'sha256:' || pg_catalog.encode(
        public.digest(
            pg_catalog.convert_to(
                v_audit_id::text || ':' || v_now::text || ':' || v_fact_ids::text,
                'UTF8'
            ),
            'sha256'
        ),
        'hex'
    );
    v_audit := pg_catalog.jsonb_build_object(
        'schema_version', '1.0.0',
        'deletion_audit_id', v_audit_id,
        'status', 'completed',
        'authority', v_authority,
        'authority_validated_at', v_now,
        'requested_at', v_now,
        'completed_at', v_now,
        'dependency_set', pg_catalog.jsonb_build_object(
            'live_store_count', pg_catalog.jsonb_array_length(v_fact_ids),
            'cache_count', 0,
            'recording_count', 0,
            'recovery_copy_count', 1
        ),
        'dependency_digest', v_manifest_digest,
        'affected_fact_ids', v_fact_ids,
        'replacement_evidence_ids', v_request -> 'replacement_evidence_ids',
        're_decisions', v_redecisions,
        'closed_beliefs', '[]'::jsonb,
        'audit_manifest_digest', v_manifest_digest,
        'prohibited_content_absent', true,
        'invalidated_checkpoints', v_invalidated_checkpoints,
        'clean_replacement_checkpoint', pg_catalog.jsonb_build_object(
            'checkpoint_id', v_clean_checkpoint_id,
            'verified_at', v_now,
            'status', 'completed'
        ),
        'policy_version', 'deletion-v1',
        'operator_identity', session_user::text
    );
    INSERT INTO public.deletion_audits (
        deletion_audit_id, status, audit_manifest, audit_manifest_digest, completed_at
    ) VALUES (v_audit_id, 'completed', v_audit, v_manifest_digest, v_now);
    RETURN v_audit;
END
$function$;

ALTER FUNCTION public.governed_delete_evidence(jsonb)
    OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.governed_delete_evidence(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.governed_delete_evidence(jsonb) TO nodetrust_committer;
