-- PostgreSQL identity sequences do not roll back. Assign committed outbox positions
-- transactionally so validation/failure cannot leave holes in the projector's ordered stream.
CREATE FUNCTION public.assign_outbox_position()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(5641496753527891026);
    SELECT COALESCE(max(event_id), 0) + 1 INTO NEW.event_id FROM public.outbox_events;
    RETURN NEW;
END
$$;
ALTER FUNCTION public.assign_outbox_position() OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.assign_outbox_position() FROM PUBLIC;
CREATE TRIGGER assign_outbox_position BEFORE INSERT ON public.outbox_events
    FOR EACH ROW EXECUTE FUNCTION public.assign_outbox_position();

-- Human authorization applies to a frozen, adjudicated batch, never to a judge verdict.
CREATE TABLE public.knowledge_changes (
    run_id uuid PRIMARY KEY,
    batch_hash text NOT NULL CHECK (batch_hash ~ '^[0-9a-f]{64}$'),
    batch jsonb NOT NULL,
    status text NOT NULL CHECK (status IN ('prepared', 'committed', 'cancelled', 'undone')),
    prepared_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL DEFAULT clock_timestamp() + interval '1 hour',
    scope uuid[] NOT NULL,
    before_state jsonb NOT NULL,
    committed_state jsonb,
    receipt jsonb,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE public.knowledge_change_events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES public.knowledge_changes(run_id),
    action text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE public.knowledge_changes OWNER TO nodetrust_commit_function_owner;
ALTER TABLE public.knowledge_change_events OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.knowledge_changes, public.knowledge_change_events FROM PUBLIC;

CREATE FUNCTION public.knowledge_scope_snapshot(entity_ids uuid[], batch_run_id uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
SELECT jsonb_build_object(
    'facts', COALESCE((SELECT jsonb_agg(to_jsonb(f) ORDER BY fact_id, version_no)
        FROM public.fact_versions f WHERE subject_id = ANY(entity_ids) OR object_id = ANY(entity_ids)), '[]'::jsonb),
    'entities', COALESCE((SELECT jsonb_agg(to_jsonb(e) ORDER BY internal_id)
        FROM public.entities e WHERE internal_id = ANY(entity_ids)), '[]'::jsonb),
    'aliases', COALESCE((SELECT jsonb_agg(to_jsonb(a) ORDER BY alias_id)
        FROM public.entity_aliases a WHERE entity_id = ANY(entity_ids)), '[]'::jsonb),
    'resolutions', COALESCE((SELECT jsonb_agg(to_jsonb(r) ORDER BY decision_id)
        FROM public.resolution_decisions r WHERE left_id = ANY(entity_ids) OR right_id = ANY(entity_ids)), '[]'::jsonb),
    'tasks', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY task_id)
        FROM public.research_tasks t WHERE run_id = batch_run_id), '[]'::jsonb)
)
$$;
ALTER FUNCTION public.knowledge_scope_snapshot(uuid[],uuid) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.knowledge_scope_snapshot(uuid[],uuid) FROM PUBLIC;

CREATE FUNCTION public.knowledge_change_result(identifier uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
SELECT jsonb_build_object(
    'run_id', run_id, 'batch_hash', batch_hash, 'status', status,
    'prepared_at', prepared_at, 'expires_at', expires_at, 'changed_at', changed_at,
    'claimset_id', batch #>> '{signed_claimset,payload,claimset_id}',
    'ingestion_config_hash', batch #>> '{run_state,config_hash}',
    'changes', batch -> 'fact_projections', 'decisions', batch -> 'decision_events',
    'follow_up_count', jsonb_array_length(batch -> 'follow_up_tasks'),
    'accepted_facts', CASE WHEN status = 'committed' THEN
        (SELECT COALESCE(jsonb_agg(f -> 'fact_id'), '[]'::jsonb)
         FROM jsonb_array_elements(batch -> 'fact_projections') f) ELSE '[]'::jsonb END,
    'graph_status', CASE WHEN status NOT IN ('committed', 'undone') THEN 'not_applicable'
        WHEN EXISTS (SELECT 1 FROM public.outbox_events o
          WHERE projected_at IS NULL AND (o.payload ->> 'knowledge_change_run_id' = run_id::text
            OR (o.aggregate_type = 'fact' AND o.aggregate_id IN
                (SELECT (f ->> 'fact_id')::uuid FROM jsonb_array_elements(batch -> 'fact_projections') f))))
        THEN 'pending' ELSE 'synced' END
) FROM public.knowledge_changes WHERE run_id = identifier
$$;
ALTER FUNCTION public.knowledge_change_result(uuid) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.knowledge_change_result(uuid) FROM PUBLIC;

CREATE FUNCTION public.prepare_knowledge_change(commit_batch jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    identifier uuid := (commit_batch #>> '{run_state,run_id}')::uuid;
    digest text := encode(public.digest(commit_batch::text, 'sha256'), 'hex');
    existing public.knowledge_changes%ROWTYPE;
    entities uuid[];
    baseline jsonb;
BEGIN
    -- Serialize against ordinary writers too; no locks survive the preparation transaction.
    LOCK TABLE public.fact_versions, public.entities, public.entity_aliases,
        public.resolution_decisions, public.research_tasks IN SHARE ROW EXCLUSIVE MODE;
    SELECT * INTO existing FROM public.knowledge_changes WHERE run_id = identifier FOR UPDATE;
    IF FOUND THEN
        IF existing.batch #> '{signed_claimset,payload}' IS DISTINCT FROM commit_batch #> '{signed_claimset,payload}' THEN
            RAISE EXCEPTION 'Prepared claims changed; start a new preparation' USING ERRCODE = '23514';
        END IF;
        -- A retried adjudicator cannot replace the first durable batch or its review hash.
        RETURN public.knowledge_change_result(identifier);
    END IF;
    IF EXISTS (SELECT 1 FROM public.commit_receipts WHERE semantic_artifact_digest =
        commit_batch #>> '{run_state,semantic_projection,semantic_digest}') THEN
        RAISE EXCEPTION 'This batch was already committed; no duplicate changes were prepared' USING ERRCODE = '23514';
    END IF;
    SELECT COALESCE(array_agg(DISTINCT id), ARRAY[]::uuid[]) INTO entities FROM (
        SELECT (f ->> 'subject_id')::uuid id FROM jsonb_array_elements(commit_batch -> 'fact_projections') f
        UNION SELECT (f ->> 'object_id')::uuid FROM jsonb_array_elements(commit_batch -> 'fact_projections') f
    ) ids;
    baseline := public.knowledge_scope_snapshot(entities, identifier);
    -- Run the real write function and force deferred constraints, then roll back its subtransaction.
    BEGIN
        PERFORM public.commit_claimset(commit_batch);
        SET CONSTRAINTS ALL IMMEDIATE;
        RAISE EXCEPTION USING ERRCODE = 'NT001', MESSAGE = 'validation completed';
    EXCEPTION WHEN SQLSTATE 'NT001' THEN NULL;
    END;
    INSERT INTO public.knowledge_changes(run_id, batch_hash, batch, status, scope, before_state)
        VALUES (identifier, digest, commit_batch, 'prepared', entities, baseline);
    INSERT INTO public.knowledge_change_events(run_id, action) VALUES (identifier, 'prepared');
    RETURN public.knowledge_change_result(identifier);
END
$$;
ALTER FUNCTION public.prepare_knowledge_change(jsonb) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.prepare_knowledge_change(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.prepare_knowledge_change(jsonb) TO nodetrust_committer;

CREATE FUNCTION public.decide_knowledge_change(identifier uuid, expected_hash text, action text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    change public.knowledge_changes%ROWTYPE;
    fact jsonb;
    previous jsonb;
    restored public.fact_versions%ROWTYPE;
    moment timestamptz := clock_timestamp();
    v_receipt jsonb;
BEGIN
    IF action NOT IN ('confirm', 'cancel', 'undo', 'status') OR action IS NULL THEN
        RAISE EXCEPTION 'Unsupported database change action' USING ERRCODE = '23514';
    END IF;
    LOCK TABLE public.fact_versions, public.entities, public.entity_aliases,
        public.resolution_decisions, public.research_tasks IN SHARE ROW EXCLUSIVE MODE;
    SELECT * INTO STRICT change FROM public.knowledge_changes WHERE run_id = identifier FOR UPDATE;
    IF expected_hash IS DISTINCT FROM change.batch_hash THEN
        RAISE EXCEPTION 'Changes do not match the reviewed batch; reload the preview' USING ERRCODE = '23514';
    END IF;
    IF action = 'status' OR (action = 'confirm' AND change.status = 'committed')
        OR (action = 'cancel' AND change.status = 'cancelled')
        OR (action = 'undo' AND change.status = 'undone') THEN
        RETURN public.knowledge_change_result(identifier);
    END IF;
    IF action = 'cancel' AND change.status = 'prepared' THEN
        UPDATE public.knowledge_changes SET status = 'cancelled', changed_at = moment WHERE run_id = identifier;
    ELSIF action = 'confirm' AND change.status = 'prepared' THEN
        IF clock_timestamp() >= change.expires_at THEN
            RAISE EXCEPTION 'Preview expired; prepare a new batch before confirming' USING ERRCODE = '23514';
        END IF;
        IF public.knowledge_scope_snapshot(change.scope, identifier) IS DISTINCT FROM change.before_state THEN
            RAISE EXCEPTION 'Related knowledge changed; prepare and review a new batch' USING ERRCODE = '40001';
        END IF;
        v_receipt := public.commit_claimset(change.batch);
        SET CONSTRAINTS ALL IMMEDIATE;
        UPDATE public.knowledge_changes SET status = 'committed', changed_at = moment,
            committed_state = public.knowledge_scope_snapshot(change.scope, identifier), receipt = v_receipt
            WHERE run_id = identifier;
    ELSIF action = 'undo' AND change.status = 'committed' THEN
        IF public.knowledge_scope_snapshot(change.scope, identifier) IS DISTINCT FROM change.committed_state THEN
            RAISE EXCEPTION 'Later changes depend on this batch; prepare a correction instead' USING ERRCODE = '40001';
        END IF;
        -- Close belief time only. Undo does not assert that a real-world relationship ended.
        FOR fact IN SELECT value FROM jsonb_array_elements(change.batch -> 'fact_projections') LOOP
            moment := greatest(moment, (fact ->> 'recorded_from')::timestamptz + interval '1 microsecond');
            UPDATE public.fact_versions SET recorded_to = moment, status = 'superseded',
                record = record || jsonb_build_object('recorded_to', moment, 'status', 'superseded', 'undone_by', identifier)
                WHERE fact_id = (fact ->> 'fact_id')::uuid AND version_no = (fact ->> 'version_no')::integer;
            INSERT INTO public.outbox_events(aggregate_type, aggregate_id, event_type, payload, occurred_at)
                VALUES ('fact', (fact ->> 'fact_id')::uuid, 'fact.retracted',
                    jsonb_build_object('fact_id', fact -> 'fact_id', 'version_no', fact -> 'version_no',
                        'recorded_to', moment, 'knowledge_change_run_id', identifier), moment);
            SELECT value INTO previous FROM jsonb_array_elements(change.before_state -> 'facts')
                WHERE value ->> 'fact_id' = fact ->> 'fact_id' AND value ->> 'status' = 'accepted'
                  AND value ->> 'recorded_to' IS NULL;
            IF FOUND THEN
                restored := jsonb_populate_record(NULL::public.fact_versions, previous);
                restored.change_id := gen_random_uuid();
                restored.version_no := (fact ->> 'version_no')::integer + 1;
                restored.recorded_from := moment;
                restored.recorded_to := NULL;
                restored.semantic_artifact_digest := NULL;
                restored.record := restored.record || jsonb_build_object('version_no', restored.version_no,
                    'recorded_from', moment, 'recorded_to', NULL, 'status', 'accepted', 'change_op', 'restore',
                    'restored_by', identifier);
                INSERT INTO public.fact_versions SELECT restored.*;
                INSERT INTO public.fact_evidence(fact_id, version_no, evidence_id)
                    SELECT restored.fact_id, restored.version_no, evidence_id FROM public.fact_evidence
                    WHERE fact_id = restored.fact_id AND version_no = (previous ->> 'version_no')::integer;
                INSERT INTO public.outbox_events(aggregate_type, aggregate_id, event_type, payload, occurred_at)
                    VALUES ('fact', restored.fact_id, 'fact.accepted',
                        restored.record || jsonb_build_object('knowledge_change_run_id', identifier), moment);
            END IF;
        END LOOP;
        UPDATE public.research_tasks SET status = 'cancelled' WHERE run_id = identifier AND status = 'pending';
        UPDATE public.knowledge_changes SET status = 'undone', changed_at = moment WHERE run_id = identifier;
    ELSE
        RAISE EXCEPTION 'Action is not allowed in the current database change state' USING ERRCODE = '23514';
    END IF;
    INSERT INTO public.knowledge_change_events(run_id, action) VALUES (identifier, action);
    RETURN public.knowledge_change_result(identifier);
END
$$;
ALTER FUNCTION public.decide_knowledge_change(uuid,text,text) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.decide_knowledge_change(uuid,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.decide_knowledge_change(uuid,text,text) TO nodetrust_committer;
