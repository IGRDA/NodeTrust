# Architecture

PostgreSQL stores accepted knowledge and retained evidence. Neo4j is a rebuildable projection
fed by the transactional outbox. Queries distinguish effective time from recording time.

Sources return documents. Research returns evidence. Adjudication decides whether claims become
facts. API routes and CLI commands compose these operations through small Protocol interfaces.
JSON Schema generates the Python and TypeScript boundary types.

## Capability boundaries

- Planner reads accepted knowledge through a read-only, RLS-scoped PostgreSQL role.
- Researcher and Extractor have no database credentials or handle. Source documents are untrusted.
- The isolated signer signs validated claim payloads; research processes do not hold signing keys.
- Committer verifies signatures, uses an independent judge provider, and calls database commit
  functions. Its network access is restricted to configured model endpoints.
- Every fact has a source, exact evidence, and explicit temporal provenance. Unknown values stay
  unknown; missing observations cannot retire facts.
- Runtime MCP is behind the Source boundary. Reference aggregators and hidden evaluation answers
  never enter research context.

## Operational state

Research requests are immutable snapshots. The operational file store assigns run IDs, records
ordered events, deduplicates submissions, and supports reconnect/cancellation. It contains no
accepted knowledge. Signer and committer handoffs retain the existing typed mailbox protocol.

Use existing SDKs for model transport and observability. Keep provider policy, evidence checks,
temporal semantics, and recovery logic in their owning modules. Avoid pass-through adapter classes.

## Verification

Executable behavior, database constraints, property tests, permission tests, and import boundaries
protect behavior. CI checks typing, lint, generated drift, coverage, and runtime capabilities.
Tests describe observable behavior. Keep contracts and implementation synchronized.
