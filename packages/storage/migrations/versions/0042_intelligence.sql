-- User policy is configuration, never an accepted assertion about an entity.
CREATE TABLE public.country_risk_policy (
    revision integer PRIMARY KEY CHECK (revision > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ratings jsonb NOT NULL CHECK (jsonb_typeof(ratings) = 'array')
);
ALTER TABLE public.country_risk_policy OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.country_risk_policy FROM PUBLIC;
INSERT INTO public.country_risk_policy(revision, ratings) VALUES (1,
 '[{"country_code":"CN","level":"yellow","reason":"User policy: elevated country risk"},
   {"country_code":"RU","level":"red","reason":"User policy: high country risk"},
   {"country_code":"CU","level":"red","reason":"User policy: high country risk"}]');
CREATE VIEW public.api_country_risk_policy WITH (security_barrier = true) AS
 SELECT revision, created_at, ratings FROM public.country_risk_policy;
ALTER VIEW public.api_country_risk_policy OWNER TO nodetrust_commit_function_owner;
GRANT SELECT ON public.api_country_risk_policy TO nodetrust_api;

CREATE FUNCTION public.update_country_risk_policy(expected_revision integer, new_ratings jsonb)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE current_revision integer;
BEGIN
    PERFORM pg_advisory_xact_lock(5641496753527891027);
    SELECT max(revision) INTO current_revision FROM public.country_risk_policy;
    IF current_revision <> expected_revision THEN
        RAISE EXCEPTION 'Country policy changed; reload before saving' USING ERRCODE = '40001';
    END IF;
    IF jsonb_typeof(new_ratings) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Country ratings must be an array' USING ERRCODE = '23514';
    END IF;
    IF jsonb_array_length(new_ratings) > 249 OR EXISTS (
        SELECT 1 FROM jsonb_array_elements(new_ratings) r
        WHERE jsonb_typeof(r) IS DISTINCT FROM 'object'
           OR COALESCE(r->>'country_code', '') !~ '^[A-Z]{2}$'
           OR COALESCE(r->>'level', '') NOT IN ('yellow','red','unrated')
           OR length(trim(COALESCE(r->>'reason', ''))) NOT BETWEEN 1 AND 1000
           OR r - ARRAY['country_code','level','reason'] <> '{}'::jsonb
    ) OR (SELECT count(*) <> count(DISTINCT r->>'country_code')
          FROM jsonb_array_elements(new_ratings) r) THEN
        RAISE EXCEPTION 'Invalid or duplicate country ratings' USING ERRCODE = '23514';
    END IF;
    INSERT INTO public.country_risk_policy(revision, ratings)
        VALUES (current_revision + 1, new_ratings);
    RETURN current_revision + 1;
END $$;
ALTER FUNCTION public.update_country_risk_policy(integer,jsonb) OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.update_country_risk_policy(integer,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.update_country_risk_policy(integer,jsonb) TO nodetrust_api;

INSERT INTO public.predicate_registry (
 predicate_id, category, display_label, direction_verb, subject_types, object_types,
 required_qualifiers, optional_qualifiers, authority_ranking, creation_bar, retirement_bar,
 propagates_exposure, taxonomy_version
) VALUES
 ('HAS_COUNTRY_TIE','Activities','Country connection','has an evidenced country connection to',
 '{Company,Person,Address}','{Jurisdiction}','{country_code,country_basis}','{}','{registry,filing}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('ACQUIRED','Transactions','Acquisition of','entered an acquisition transaction for',
 '{Company,Person}','{Company}','{transaction_status,transaction_reference}',
 '{amount,currency,amount_unknown_reason}','{filing,company_disclosure}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('INVESTED_IN','Transactions','Investment in','entered an investment transaction in',
 '{Company,Person}','{Company}','{transaction_status,transaction_reference}',
 '{amount,currency,amount_unknown_reason}','{filing,company_disclosure}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('SOLD_ASSET_TO','Transactions','Asset sale to','entered an asset sale transaction with',
 '{Company,Person}','{Company,Person}','{transaction_status,transaction_reference}',
 '{amount,currency,amount_unknown_reason}','{filing,company_disclosure}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('FINANCED','Transactions','Financing of','entered a financing transaction with',
 '{Company,Person}','{Company,Person}','{transaction_status,transaction_reference}',
 '{amount,currency,amount_unknown_reason}','{filing,company_disclosure}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('LENT_TO','Financial Relationships','Loan to','lent to',
 '{Company,Person}','{Company,Person}','{transaction_reference}',
 '{amount,currency,amount_unknown_reason}','{filing,registry}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('PAID','Financial Relationships','Payment to','paid',
 '{Company,Person,BankAccount}','{Company,Person,BankAccount}','{transaction_reference}',
 '{amount,currency,amount_unknown_reason}','{filing,registry}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('SUPPLIES','Business Associates','Supplies','supplies',
 '{Company,Person}','{Company,Person}','{}','{instrument}','{filing,company_disclosure}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('FINED_BY','Activities','Fined by','was fined by',
 '{Company,Person}','{Jurisdiction}','{authority,case_reference,enforcement_status}',
 '{amount,currency,measure,legal_basis}','{registry,filing}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('SETTLED_WITH','Activities','Settlement with','entered a settlement with',
 '{Company,Person}','{Jurisdiction}','{authority,case_reference,enforcement_status}',
 '{amount,currency,measure,legal_basis}','{registry,filing}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('BANNED_BY','Activities','Banned by','was banned by',
 '{Company,Person}','{Jurisdiction}','{authority,case_reference,enforcement_status}',
 '{measure,legal_basis}','{registry,filing}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('DEBARRED_BY','Activities','Debarred by','was debarred by',
 '{Company,Person}','{Jurisdiction}','{authority,case_reference,enforcement_status}',
 '{measure,legal_basis}','{registry,filing}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2'),
 ('SUBJECT_TO_PROCEEDING_BY','Activities','Official proceeding by','is subject to an official proceeding by',
 '{Company,Person}','{Jurisdiction}','{authority,case_reference,enforcement_status}',
 '{measure,legal_basis}','{registry,filing}',
 'single_authoritative','positive_evidence_only','not_at_all','2026.09.2')
ON CONFLICT (predicate_id) DO NOTHING;

-- Preserve the existing commit function and all its guards; narrow INV-014 to ownership.
-- A sourced announcement is a transaction fact, but cannot manufacture an ownership edge.
DO $$
DECLARE definition text; old_guard text := $guard$AND v_fact #>> '{qualifiers,transaction_status}' <> 'completed'$guard$;
BEGIN
    SELECT pg_get_functiondef('public.commit_claimset(jsonb)'::regprocedure) INTO definition;
    IF position(old_guard IN definition) = 0 THEN
        RAISE EXCEPTION 'Cannot locate the transaction guard in commit_claimset';
    END IF;
    definition := replace(definition, old_guard, old_guard || $guard$
           AND v_fact ->> 'predicate' IN ('OWNS','BENEFICIALLY_OWNS','DIRECT_PARENT_OF',
               'ULTIMATE_PARENT_OF','CONTROLS','HAS_CONTROLLER','OWNED_OR_CONTROLLED_BY',
               'OWNS_CONTROLS_OR_OPERATES')$guard$);
    -- Only the new vocabulary requires these qualifiers; legacy facts remain compatible.
    definition := replace(definition, $anchor$IF v_fact ->> 'run_id' IS DISTINCT FROM$anchor$,
    $validation$IF EXISTS (
            SELECT 1 FROM public.predicate_registry registry,
                unnest(registry.required_qualifiers) AS required(key)
            WHERE registry.predicate_id = v_fact ->> 'predicate'
              AND registry.taxonomy_version = '2026.09.2'
              AND COALESCE(trim(v_fact #>> ARRAY['qualifiers', required.key]), '') = ''
        ) THEN
            RAISE EXCEPTION 'Required relationship qualifier is missing' USING ERRCODE = '23514';
        END IF;
        IF v_fact #>> '{qualifiers,transaction_status}' IS NOT NULL
           AND v_fact #>> '{qualifiers,transaction_status}' NOT IN
               ('rumored','announced','signed','approved','completed','terminated') THEN
            RAISE EXCEPTION 'Invalid transaction status' USING ERRCODE = '23514';
        END IF;
        IF v_fact ->> 'predicate' IN ('FINED_BY','BANNED_BY','DEBARRED_BY')
           AND COALESCE(v_fact #>> '{qualifiers,enforcement_status}', '') NOT IN
               ('decided','appealed','reversed','lifted') THEN
            RAISE EXCEPTION 'Allegations must be recorded as proceedings, not penalties' USING ERRCODE = '23514';
        END IF;
        IF v_fact ->> 'predicate' = 'SETTLED_WITH'
           AND COALESCE(v_fact #>> '{qualifiers,enforcement_status}', '') NOT IN
               ('settled','appealed','reversed') THEN
            RAISE EXCEPTION 'A settlement requires evidenced settlement status' USING ERRCODE = '23514';
        END IF;
        IF v_fact ->> 'run_id' IS DISTINCT FROM$validation$);
    EXECUTE definition;
END $$;
