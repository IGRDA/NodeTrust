# NodeTrust

An analyst workbench for evidence-backed company intelligence. Research companies and people,
inspect sources, explore relationships and country-risk signals, and review proposed knowledge
before accepting it. PostgreSQL retains accepted facts and evidence; Neo4j is a rebuildable projection.

A new installation starts with an empty database. Setup does not populate example companies,
run research, call paid models, or execute the historical population script.

## Two-minute walkthrough

![Animated NodeTrust walkthrough: graph discovery, queries, research and Company Brain](docs/media/nodetrust-walkthrough.gif)

The short animated preview plays directly above. For the full walkthrough,
[download the MP4](docs/media/nodetrust-walkthrough.mp4?raw=true) · 1:56 · 1080p · 5 MB ·
[Caption transcript](docs/media/nodetrust-walkthrough.vtt)

- **0:03** Discover Repsol’s leadership and transactions; filter and save the graph.
- **0:20** Inspect relationship dates and temporal controls, then export a graph image.
- **0:34** Query Bloomberg entities with SQL and summarize graph relationships with Cypher.
- **0:53** Configure research and review findings with quotations and source links.
- **1:15** Follow Company Brain’s delegated tasks, deliverables and open questions.
- **1:38** Review evaluation coverage.

Recorded from the actual local app using retained public-source company examples. Research and
Company Brain results are saved runs from September 2026; the worker was offline during recording.
No new research was submitted and no accepted facts were changed. Captions are included on screen;
the video has no audio. These historical examples illustrate workflows, not current compliance findings.

## Project status and review

NodeTrust is an experimental, self-hosted workbench. It supports source inspection,
relationship exploration, research and human review of proposed knowledge. It is not a
validated compliance service; retained examples are test inputs, not current findings.

For a product review, start with [architecture](docs/architecture.md),
[the domain model](docs/10-domain/) and the local setup below. Research and model calls
require your own configuration. Local investigations, credentials and research outputs
are not distributed with the source.

No project-wide reuse license has been granted. Third-party dependencies, fonts and
retained source excerpts remain subject to their own terms; see [third-party notices](THIRD_PARTY_NOTICES.txt).

## Local setup

Install Git, [Docker with Compose v2](https://docs.docker.com/compose/install/),
[uv](https://docs.astral.sh/uv/getting-started/installation/), Node **24.20.0**, and
[pnpm **11.25.0**](https://pnpm.io/installation). Python **3.12.13** is pinned in the
workspace; uv can download it. Start Docker Desktop, or the Docker Engine on Linux.

```sh
git clone https://github.com/IGRDA/NodeTrust.git
cd NodeTrust
uv sync --frozen --all-packages
pnpm install --frozen-lockfile
uv run nodetrust dev up
```

The last command generates local passwords, waits for PostgreSQL, applies migrations,
provisions the restricted API login, builds the API and web images, and waits for readiness.
The first image build needs internet access and can take several minutes. Keep the checkout
in a directory shared with Docker (typically your home directory on macOS), and allow disk
space inside the Docker VM for images, build cache and database growth.

Open **http://localhost:5173**. The API is at http://localhost:8000; PostgreSQL listens on
127.0.0.1:55432. All published ports bind to loopback. Check the installation:

```sh
curl --fail http://localhost:8000/readyz
curl --fail http://localhost:5173/health
curl --fail http://localhost:5173/api/v1/workbench/config
```

Each response must be JSON. The web server forwards `/api/v1/...` to the API. HTML from
an API request means you are using the wrong frontend/proxy configuration.

```sh
uv run nodetrust dev down   # Stop services; keep database and retained files.
uv run nodetrust dev up     # Rebuild changed code and apply pending migrations.
uv run nodetrust db migrate # Apply migrations separately to a running local stack.
```

Passwords live in `.dev-secrets/env` with private permissions. Keep that file with this
installation: deleting it while keeping the PostgreSQL volume causes a password mismatch.
Do not commit it, copy real credentials into example files, or delete volumes to resolve a
startup error. Inspect local service logs privately:

```sh
docker compose --env-file .dev-secrets/env -f compose.dev.yaml --profile dev ps
docker compose --env-file .dev-secrets/env -f compose.dev.yaml --profile dev logs --tail 80
```

For occupied ports, export overrides **before every lifecycle command**:

```sh
export NODETRUST_DEV_POSTGRES_PORT=55449
export NODETRUST_DEV_API_PORT=18049
export NODETRUST_DEV_WEB_PORT=15149
uv run nodetrust dev up
# Open http://localhost:15149
```

Use a separate checkout and `COMPOSE_PROJECT_NAME` for an independent installation.
Changing a port changes its connection address; it does not migrate an existing database.

## Frontend development and research

The Docker quick start already serves the frontend. To edit it with live reload, run a second
frontend on a different port:

```sh
NODETRUST_API_ORIGIN=http://127.0.0.1:8000 pnpm --filter @nodetrust/web exec vite \
  --config vite.config.ts --host 127.0.0.1 --port 5199 --strictPort
```

Open http://localhost:5199. Set the API origin to your overridden API port if needed.
`pnpm dev:workbench` is for an **already configured host API on port 8001**; it is not the
Docker quick-start command.

The three-service quick start supports browsing accepted knowledge and the UI. Research needs
a separately configured, database-free worker, a model CLI or provider configuration, and search
access. Adding findings to the database also needs an isolated signer and committer, approved
source policies, and a judge from a different provider than the extractor. The UI reports which
connections are available; merely starting the web app does not enable those capabilities.

Follow [local runtime configuration](docs/local-runtime.md) for research, search, ingestion,
model budgets, and Neo4j. Use `compose.local-live.yaml` or the isolated role topology in
`compose.yaml` for worker deployments. The obsolete `mvp-research` profile was removed because
it gave a research producer bootstrap database credentials.

## Run on a cloud VM

For a personal cloud installation, use a Linux VM with Docker Compose, Git, uv, Node and pnpm
at the versions above. Clone into a directory owned by your unprivileged deployment user and
run the same local setup commands. Use persistent VM storage for Docker volumes and retain the
private credentials file. Stop and start the stack with `nodetrust dev down/up`.

Keep application and database ports closed in the cloud firewall. Allow SSH only from your
trusted addresses. From your laptop, forward the web port over SSH:

```sh
ssh -N -L 5173:127.0.0.1:5173 your-user@your-vm
```

Then open http://localhost:5173 on your laptop. Change the left port if it is already occupied,
e.g. `-L 15149:127.0.0.1:5173` and open http://localhost:15149.

The workbench does **not** provide multi-user authentication or tenant isolation. Do not expose
it directly to the public internet. A shared service needs an authenticated HTTPS gateway,
access controls, managed secrets, backups and restore testing, and the role-separated worker
network topology. See [operations](docs/40-operations/) and [security](SECURITY.md).
The VM procedure reuses the local Compose setup; it is not an automated managed-cloud deployment.

## Checks

```sh
uv run pytest
uv run mypy --strict packages apps
uv run ruff check .
./scripts/verify-generated.sh .
pnpm build
pnpm --filter @nodetrust/web exec playwright install chromium
pnpm test:web
```

The full regression suite is not currently green; this is a development snapshot, not a
passing release candidate. Keep all quality gates enabled when reviewing changes.

Live integration tests require their documented disposable services and credentials; unavailable
integrations are not passes. Browser tests use Playwright. Set `NODETRUST_WEB_BASE_URL` when
using a frontend other than port 5173. Never run tests against a database containing your research.

To verify a new, empty installation against its real API (no browser request mocks):

```sh
NODETRUST_SETUP_TEST=1 NODETRUST_WEB_BASE_URL=http://127.0.0.1:5173 \
  pnpm --filter @nodetrust/web exec playwright test tests/setup.spec.ts
```

Before publishing, follow the [public-release security checklist](SECURITY.md). It covers Git
history as well as current files; deleting a leaked credential does not revoke it.

## Structure

- `apps/web`: React and Cytoscape analyst interface.
- `apps/api`, `apps/cli`, `apps/worker`: HTTP, operator commands, and capability-separated workers.
- `packages`: domain, storage, sources, models, orchestration, evaluation, and observability.
- `contracts/schema`: source for generated Python and TypeScript types; never edit generated files.
- `contracts/features`: executable behavior scenarios.

Only database commit functions accept facts. Every accepted fact needs a source, evidence span,
and explicit temporal provenance. Unknown values remain unknown. Hidden evaluation answers stay
outside this checkout. See [architecture](docs/architecture.md) and [INDEX.md](INDEX.md).
