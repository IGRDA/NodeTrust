-- CTR-034: persist the public audit-chain identity as an indexed PostgreSQL fact-version key.
--
-- A citation-chain URL is an immutable retained identity, not a request to scan or
-- reconstruct fact versions.  The UUID algorithm matches the established public
-- Python projection: UUIDv5(namespace, "{fact_id}:{version_no}").

CREATE OR REPLACE FUNCTION public.nodetrust_citation_chain_id(
    p_fact_id uuid,
    p_version_no integer
)
RETURNS uuid
LANGUAGE plpgsql
IMMUTABLE
STRICT
SET search_path = pg_catalog
AS $function$
DECLARE
    v_digest bytea;
    v_hex text;
BEGIN
    IF p_version_no < 1 THEN
        RAISE EXCEPTION 'citation-chain version must be at least one'
            USING ERRCODE = '22023';
    END IF;

    v_digest := public.digest(
        pg_catalog.decode('f3b58dbaef695d7089f8c56d24ad374a', 'hex')
        || pg_catalog.convert_to(p_fact_id::text || ':' || p_version_no::text, 'UTF8'),
        'sha1'
    );
    v_digest := pg_catalog.set_byte(
        v_digest,
        6,
        (pg_catalog.get_byte(v_digest, 6) & 15) | 80
    );
    v_digest := pg_catalog.set_byte(
        v_digest,
        8,
        (pg_catalog.get_byte(v_digest, 8) & 63) | 128
    );
    v_hex := pg_catalog.encode(pg_catalog.substr(v_digest, 1, 16), 'hex');
    RETURN (
        pg_catalog.substr(v_hex, 1, 8) || '-'
        || pg_catalog.substr(v_hex, 9, 4) || '-'
        || pg_catalog.substr(v_hex, 13, 4) || '-'
        || pg_catalog.substr(v_hex, 17, 4) || '-'
        || pg_catalog.substr(v_hex, 21, 12)
    )::uuid;
END
$function$;

ALTER FUNCTION public.nodetrust_citation_chain_id(uuid, integer)
    OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.nodetrust_citation_chain_id(uuid, integer) FROM PUBLIC;

CREATE TABLE public.citation_chain_index (
    citation_chain_id uuid PRIMARY KEY,
    fact_id uuid NOT NULL,
    version_no integer NOT NULL CHECK (version_no >= 1),
    CONSTRAINT citation_chain_index_fact_version_key UNIQUE (fact_id, version_no),
    CONSTRAINT citation_chain_index_fact_version_fk
        FOREIGN KEY (fact_id, version_no)
        REFERENCES public.fact_versions (fact_id, version_no)
        ON DELETE RESTRICT
);

ALTER TABLE public.citation_chain_index OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.citation_chain_index FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.index_accepted_citation_chain()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
BEGIN
    IF NEW.status = 'accepted' THEN
        INSERT INTO public.citation_chain_index (
            citation_chain_id,
            fact_id,
            version_no
        ) VALUES (
            public.nodetrust_citation_chain_id(NEW.fact_id, NEW.version_no),
            NEW.fact_id,
            NEW.version_no
        );
    END IF;
    RETURN NEW;
END
$function$;

ALTER FUNCTION public.index_accepted_citation_chain()
    OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON FUNCTION public.index_accepted_citation_chain() FROM PUBLIC;

CREATE TRIGGER index_accepted_citation_chain_after_insert
AFTER INSERT ON public.fact_versions
FOR EACH ROW EXECUTE FUNCTION public.index_accepted_citation_chain();

INSERT INTO public.citation_chain_index (citation_chain_id, fact_id, version_no)
SELECT
    public.nodetrust_citation_chain_id(fact.fact_id, fact.version_no),
    fact.fact_id,
    fact.version_no
FROM public.fact_versions AS fact
WHERE fact.status = 'accepted';

CREATE VIEW public.api_citation_chain_index
WITH (security_barrier = true, security_invoker = false)
AS
SELECT citation_chain_id, fact_id, version_no
FROM public.citation_chain_index;

ALTER VIEW public.api_citation_chain_index OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.api_citation_chain_index FROM PUBLIC;
GRANT SELECT ON public.api_citation_chain_index TO nodetrust_api;
