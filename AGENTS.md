# Working on NodeTrust

Use `uv sync --frozen --all-packages` and `pnpm install --frozen-lockfile` for dependencies.
Run pytest, `mypy --strict`, Ruff, generated-type checks and the web build for relevant changes.
Browser tests use Playwright. Keep tests meaningful and do not lower quality thresholds.

## Architecture

- Keep API routes and CLI commands thin; put behavior in the owning package.
- Prefer small Protocol interfaces, composition, and existing libraries over wrappers or inheritance.
- JSON Schema in `contracts/schema/` generates Python and TypeScript types. Never edit generated files.
- Preserve existing behavior and bookmarks. Keep comments that explain non-obvious decisions.

## Runtime boundaries

- PostgreSQL is authoritative; Neo4j is rebuildable from retained evidence and PostgreSQL.
- Accepted facts require a source, evidence span, and explicit temporal provenance.
- Only commit functions write accepted facts. Never add direct fact writes for tests.
- Planner database access is RLS-scoped and read-only. Researcher and Extractor have no DB handle.
- Committer has only allowlisted model egress; all documents enter through the Source port.
- Judge provider must differ from extractor provider. No silent model fallback.
- Unknown values remain unknown. Absence is not evidence that a relationship ended.
- OpenSanctions and pre-linked reference graphs are never research sources.
- Never access `../NodeTrust-eval-sealed`; use aggregate scoring through `nodetrust eval score`.
- Keep hidden evaluation answers outside agent-readable storage. Version evaluator changes explicitly.

## Local data

Do not execute the historical population entry point unless the user explicitly asks to run it.
Use disposable databases and retained fixtures for tests. Never expose credentials in logs.
