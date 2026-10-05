# Curated data and historical population

`packages/sources/fixtures/corpus/manifest.toml` identifies company roots and retained documents.
GLEIF supplies registered entities and ownership records, SEC filings supply issuer/officer evidence,
and government sanctions lists supply their own designations. Reference aggregators are not sources.

Retain exact source bytes and hashes. Preserve publication, effective, retrieval, and recording times
separately. Missing dates remain unknown; current source state does not reconstruct historical knowledge.

## Prepared population entry point

`scripts/populate-history --start YYYY-MM-DD --manifest PATH` prepares a coverage report.
The end defaults to the execution date in UTC. `--apply` explicitly submits bounded ingestion runs;
`--checkpoint PATH` resumes without submitting the same batch twice. Each run still needs independent
adjudication and the normal commit functions before any accepted fact exists.

The entry point is not part of setup or test automation. It has not been executed for this change.
Tests exercise planning/checkpoint functions with fixtures and fake submission ports.
Undated documents and unsupported historical periods appear as coverage gaps rather than invented history.
