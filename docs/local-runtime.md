# Local runtime

Install dependencies with `uv sync --frozen --all-packages` and `pnpm install --frozen-lockfile`.
Use Node 24.20.0 and Python 3.12.13, as pinned in the manifests.

`uv run nodetrust dev up` starts PostgreSQL, applies migrations, builds the API and web app,
and waits for all three services to be healthy. Open http://localhost:5173.
See [the quick start](../README.md#local-setup) for prerequisites and port overrides.
`uv run nodetrust dev down` stops the development stack without deleting data.
`uv run nodetrust db migrate` applies pending migrations.

For frontend development alongside Docker, run
`pnpm --filter @nodetrust/web exec vite --config vite.config.ts --host 127.0.0.1 --port 5199 --strictPort`;
Vite proxies `/api/v1` to the API on port 8000 by default. Existing profile, path, screening, watch-target, and delta URLs remain valid.

The local research workbench uses the host API on port 8001 and web app on port 5199.
With that API and the research worker running, `pnpm dev:workbench` starts the frontend
with the explicit Vite configuration and correct API proxy. Open `http://localhost:5199`.
Do not confuse it with an older Docker web build on port 5173. After backend changes,
apply migrations and restart the host API and research worker to load the new code.
The `/api/v1/workbench/config` and `/api/v1/country-risk-policy` URLs on port 5199 must
return JSON; HTML indicates a missing or misdirected proxy, not missing research history.

## Research workbench

`/brain` coordinates an objective into up to three linked research runs and records their
handoffs and outcomes. `/research` runs the same researcher independently with custom
instructions, source modes and model settings. Save researcher defaults to reuse them in
Company Brain on the same browser. The Knowledge Steward proposes supported findings for
review after research. Approval queues ingestion from the exact retained snapshot; a commit receipt
confirms adjudication. Dismissal cancels queued ingestion atomically. Committed changes require
evidence-backed corrections, not deletion of history. Brain investigations share one budget across planning and
all child tasks; they produce evidence previews. Open a research run to inspect sources or ingest.
The coordinator receives task metadata, never fetched source content. Follow-up objectives
carry the previous objective and status; research reports remain linked for inspection.


The API and database-free research worker share `NODETRUST_WORKBENCH_ROOT` (default
`artifacts/workbench`). Run `uv run nodetrust-workbench-worker` in a shell without database
credentials. Worker startup rejects database environment variables. The UI reports worker availability.

`NODETRUST_WORKBENCH_MODELS` optionally names a JSON model catalog. Without it, the catalog
uses the installed Codex and Claude subscription CLIs with tools disabled. No provider fallback occurs.
Paid models require explicit token prices in the catalog and a per-run spending cap.

`NODETRUST_SEARXNG_URL` defaults to `http://127.0.0.1:8088`. Use the `search` profile in
`compose.workbench.yaml` to run SearXNG with JSON search enabled.
`NODETRUST_SOURCE_REGISTRY` optionally names a host-to-source-record JSON object. Public HTTP(S) sites can supply research previews, subject to robots and network restrictions.
Unregistered sites are marked preview-only and cannot supply canonical database evidence until
a source policy is approved. Source failures expose actionable reasons.
SEC retrieval also requires `NODETRUST_SEC_CONTACT_EMAIL` on the research worker. Use a public
project contact: the adapter sends it only to SEC as part of its declared NodeTrust User-Agent.
An HTTP 403 remains a refusal; the adapter does not retry with a browser identity or a proxy.

Langfuse export uses `LANGFUSE_BASE_URL`, `LANGFUSE_PUBLIC_KEY`, and `LANGFUSE_SECRET_KEY`.
These credentials must remain outside Git. Run events survive an unavailable telemetry backend.
The main Compose stack includes the Langfuse worker, dedicated PostgreSQL, ClickHouse, Redis,
and object storage. Set `LANGFUSE_POSTGRES_PASSWORD`, `LANGFUSE_CLICKHOUSE_PASSWORD`,
`LANGFUSE_REDIS_PASSWORD`, and `LANGFUSE_MINIO_PASSWORD` alongside the existing Langfuse secrets.
Infrastructure follows the [upstream deployment](https://github.com/langfuse/langfuse/blob/v3.110.0/docker-compose.yml).

To enable ingestion, set `NODETRUST_WORKBENCH_INGEST_CONFIG` to a live canonical RunConfig,
`NODETRUST_WORKBENCH_UNSIGNED_MAILBOX` to the isolated signer's input, and
`NODETRUST_WORKBENCH_RECEIPTS` to a committer-owned receipt directory (API and research worker read-only).
Set `NODETRUST_WORKBENCH_COMMANDS` on the API and committer to a separate API-owned command directory
(committer read-only; never mounted into Researcher/Extractor). Apply storage migrations first.
Set `NODETRUST_WORKBENCH_CONNECTION_HEALTH` on the API to the signer/committer heartbeat directory.
Both processes must report the same frozen config hash and have a heartbeat less than 30 seconds old;
setting mailbox paths alone no longer enables Prepare.
The selected extractor must match the frozen ingestion config. Keep signing keys and database
credentials in their existing isolated processes. Preview needs none of these ingestion settings.

The local macOS runner is `python -m nodetrust_worker.workbench_connection signer|committer
--profile <private-profile>`. The profile contains `run-config.json`, `judge-binding.json`,
`signer-private.pem`, `committer-dsn`, and separate `unsigned`, `signed`, `artifacts`, `commands`,
`receipts`, and `health` directories. Keep it outside Git with private directory/file permissions.
The judge binding's `transport.request_limit` bounds judge calls per preparation, one per claim and
cited span (plus one re-check for a relationship the database already holds); 60 covers a
Company Brain task with several findings, and retries of the same preparation share that budget.
Launch each role with its matching `infra/sandbox/workbench-*.sb` profile through `sandbox-exec`,
passing absolute `PROFILE` and `SECRETS` parameters. Startup refuses unrestricted network or access
to the other role's credential. The committer profile allows local PostgreSQL on 55432 and the
existing restricted model CONNECT proxy on 18089 only; configure both uppercase HTTP proxy
variables to that proxy. Its allowlist must contain only the frozen judge provider's model endpoint.
CLI children inherit the proxy but never database credentials. Container deployments use the
existing isolated role topology instead.

Add to database adjudicates and validates the exact batch in a rolled-back PostgreSQL subtransaction.
The UI then offers Confirm or Cancel. Confirm rechecks related knowledge and commits atomically;
previews expire after one hour. Undo closes belief versions, restores prior versions, and cancels
pending follow-ups without deleting provenance or changing world-time dates. Related changes block
confirmation/undo. PostgreSQL outbox receipts distinguish pending from completed graph projection.

Cypher requires `NODETRUST_QUERY_NEO4J_URI`, `NODETRUST_QUERY_NEO4J_USER`, and
`NODETRUST_QUERY_NEO4J_PASSWORD` on the API for a Neo4j reader role. The console refuses privileged accounts.
Community Edition cannot provide this role. For a local Enterprise instance, use
`docker compose --env-file <private-graph-env> -f compose.graph.yaml up -d --wait`.
The private file must supply `NEO4J_AUTH` and explicit licence acceptance
(`NEO4J_ACCEPT_LICENSE_AGREEMENT=eval` for evaluation or `yes` with a commercial licence).
An administrator creates a separate console user and grants only `reader`; keep administrator
credentials out of the API and all graph credentials out of the research worker.
Restart the API after setting its three query variables. Verify both a successful read and a
server-rejected write with the reader credentials. Starting Neo4j does not populate the graph;
its contents must come from the PostgreSQL projection.

## Checks

Run `uv run pytest`, `uv run mypy --strict packages apps`, `uv run ruff check .`,
`./scripts/verify-generated.sh .`, and `pnpm build` before browser acceptance.
`pnpm test:web` targets `http://127.0.0.1:5173`; override with `NODETRUST_WEB_BASE_URL`.
Live checks need their documented services and credentials. Missing integrations are not passes.
