-- A capture retains its own request, fetch time, parser and source policy snapshot.
-- Identical content remains deduplicated in the blob store, while later observations
-- must coexist without rewriting the provenance of previously accepted evidence.
ALTER TABLE public.document_versions
    DROP CONSTRAINT document_versions_document_id_sha256_key;
CREATE INDEX document_versions_content_lookup
    ON public.document_versions(document_id, sha256);
