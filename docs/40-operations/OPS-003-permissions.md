# OPS-003 — Permissions and least privilege

**Status:** Accepted · **ADR:** [architecture](../architecture.md), [architecture](../architecture.md), [architecture](../architecture.md), [architecture](../architecture.md)

## Principle

An agent should be able to write only what its contract allows, and see only what its task
needs — **enforced by the database, not by prompt discipline**. An agent that can edit
application code can edit an application-layer permission check. It cannot edit a role grant.

## Process capabilities

| Process | Egress | DB role | Notes |
|---|---|---|---|
| `planner` | **model endpoints only** | `nodetrust_planner` (**read-only + RLS**) | Never receives fetched content. Its handle is safe precisely because of that. |
| `research-worker` | **full** (via the Source port) | **none** | No connection string provisioned. Not read-only — **absent**. This is the process with attacker-controlled text in context. |
| `committer` | **allowlisted model endpoints only** | `nodetrust_committer` | May never fetch a URL, search, or read third-party content |
| `projector` | none | `nodetrust_projector` | Reads outbox, writes Neo4j |
| `api` | inbound only | `nodetrust_api` | Read-only in the MVP; no human-review action |
| `judge` | model endpoints only | `nodetrust_judge` | Read-only. No write path into what it measures. |

**"No network" was the wrong framing** and it made two documents contradict each other. The
property is **"never ingests untrusted content"**. A model endpoint is trusted — we author the
prompt and constrain the response schema. An arbitrary web page is not.

## Database roles

```sql
-- nobody, including the committer, holds table DML on facts
REVOKE INSERT, UPDATE, DELETE ON fact_versions, entities, claims FROM PUBLIC;

CREATE ROLE nodetrust_committer;
  GRANT SELECT ON <read set> TO nodetrust_committer;
  GRANT EXECUTE ON FUNCTION
    commit_claimset(jsonb), retire_fact(uuid, jsonb),
    resolve_entity(uuid, uuid, jsonb), record_follow_up(jsonb, jsonb)
  TO nodetrust_committer;

CREATE ROLE nodetrust_projector;
  GRANT SELECT ON outbox_events TO nodetrust_projector;
  GRANT EXECUTE ON FUNCTION mark_projected(bigint) TO nodetrust_projector;

CREATE ROLE nodetrust_api;
  GRANT SELECT ON <query set> TO nodetrust_api;
  -- no write function or review-decision submission in the MVP

CREATE ROLE nodetrust_judge;
  GRANT SELECT ON <eval read set> TO nodetrust_judge;

-- the Planner: read-only, and RLS-scoped to its assigned entities
CREATE ROLE nodetrust_planner;
  GRANT CONNECT ON DATABASE nodetrust TO nodetrust_planner;
  GRANT USAGE  ON SCHEMA public TO nodetrust_planner;
  GRANT SELECT ON planner_claim_status, planner_run_status TO nodetrust_planner;
  -- and nothing else. No EXECUTE, no INSERT, no temp tables.
```

The Planner surface refers to DB-002's `CommitBatch`; it does not restate that write
boundary. Deployment tooling consumes this closed manifest when creating and auditing the
roles, policies, and views.

<!-- ops-003-planner-db-surface-v1 -->
```json
{
  "id": "ops-003-planner-db-surface-v1",
  "references": ["DB-002"],
  "planner_role": "nodetrust_planner",
  "commit_argument": {
    "contract": "DB-002",
    "type": "CommitBatch"
  },
  "planner_grants": {
    "base_table_select": false,
    "execute": false,
    "select_only": ["planner_claim_status", "planner_run_status"],
    "temp": false,
    "views_only": true
  },
  "planner_authorization": {
    "caller_mutable_settings": false,
    "force_row_security": true,
    "principal_column": "planner_principal",
    "principal_identity": "session_user",
    "security_barrier": true,
    "security_invoker": false,
    "view_owner": "nodetrust_planner_view_owner",
    "view_owner_bypassrls": false,
    "view_owner_login": false
  },
  "planner_views": [
    {
      "name": "planner_claim_status",
      "scope": "assigned_resolved_subject",
      "subject_id_pointer": "/subject_ref/entity_id",
      "unresolved_subjects": "excluded"
    },
    {
      "name": "planner_run_status",
      "scope": "role"
    }
  ]
}
```

**Read-only must be the ROLE.** Not a server flag, not a proxy setting, not a linter on the
SQL string. Postgres MCP Pro's `--access-mode=restricted` was bypassable (CVE-2026-85787)
because its disallowed-input list was incomplete and crafted SQL passed validation. A role
without write privileges blocks any injected statement whatever the layer above it does.

## Commit functions are the contract

`SECURITY DEFINER` functions enforce the invariants **inside the transaction**:

- Every accepted fact has ≥1 evidence span with an `entailed` verdict.
- The judge **provider** differs from the extractor provider for that claim.
- No overlapping belief periods (also an exclusion constraint — belt and braces, deliberately).
- `valid_to` is null or ≥ `valid_from`.
- Ownership percentage in `[0,100]` or explicitly null with a reason.
- RETIRE requires a positive-evidence reference; absence observations are rejected.
- Outbox event written in the same transaction.
- Idempotent on `(semantic_artifact_digest, semantic_claim_key)`; unique replay run IDs do not
  duplicate facts.

**There is no bypass, including for tests.** Tests exercise the same functions. A test-only
write path would be a hole in the security property and would let tests pass against states
production cannot reach.

## Planner views and row-level security — progressive disclosure

```sql
-- The view owner cannot log in or bypass RLS. The Planner is not a member of it.
CREATE ROLE nodetrust_planner_view_owner NOLOGIN NOBYPASSRLS NOINHERIT;
REVOKE nodetrust_planner_view_owner FROM nodetrust_planner;

-- The owner, not the Planner, receives the minimum base-table reads needed by the views.
GRANT SELECT ON research_runs, claims TO nodetrust_planner_view_owner;
REVOKE ALL ON research_runs, claims FROM nodetrust_planner;

ALTER TABLE research_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE research_runs FORCE ROW LEVEL SECURITY;
CREATE POLICY planner_run_scope ON research_runs
  TO nodetrust_planner_view_owner
  USING (planner_principal = session_user);

ALTER TABLE claims ENABLE ROW LEVEL SECURITY;
ALTER TABLE claims FORCE ROW LEVEL SECURITY;
CREATE POLICY planner_claim_scope ON claims
  TO nodetrust_planner_view_owner
  USING (
    planner_principal = session_user
    AND (subject_ref ->> 'kind') = 'resolved'
    AND NULLIF(subject_ref ->> 'entity_id', '') IS NOT NULL
  );

-- Definer-permission views still run through the owner's forced-RLS policies. A security
-- barrier prevents caller predicates from being pushed below the authorization boundary.
ALTER VIEW planner_run_status
  SET (security_barrier = true, security_invoker = false);
ALTER VIEW planner_run_status OWNER TO nodetrust_planner_view_owner;
ALTER VIEW planner_claim_status
  SET (security_barrier = true, security_invoker = false);
ALTER VIEW planner_claim_status OWNER TO nodetrust_planner_view_owner;

GRANT SELECT ON planner_claim_status, planner_run_status TO nodetrust_planner;
REVOKE TEMPORARY ON DATABASE nodetrust FROM PUBLIC, nodetrust_planner;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC, nodetrust_planner;
```

`planner_principal` is assigned and maintained only by the database's trusted scheduling and
commit paths. The Planner cannot supply or mutate it. Policies compare it with PostgreSQL's
immutable connection identity, `session_user`; authorization never depends on a caller-set
configuration value. `planner_claim_status` additionally requires a resolved `subject_ref`
with `/subject_ref/entity_id`, so mentions and placeholders are excluded before presentation.

A role sees its own traces and its assigned resolved subjects, not the whole database. Context
is scoped to the task through DB-maintained rows — progressive disclosure at the data layer
rather than by hoping the prompt does not ask for more.

## Neo4j

One write principal: the projector. Everything else reads. Neo4j is a view; a second write
path would make it a second system of record by accident.

## Egress allowlist

```
planner, committer, judge  →  api.openai.com, api.mistral.ai, generativelanguage.googleapis.com,
                              api.groq.com, api.deepseek.com          (model endpoints only)
research-worker            →  unrestricted, but every fetch goes through the Source port,
                              which enforces robots.txt, rate limits, time-gating and
                              blob preservation
everything else            →  denied
```

Asserted by a fitness test: a non-allowlisted host cannot be resolved from the committer
container ([architecture](../architecture.md), `INV-061`).

## Secrets

API keys are read from the environment at process start, never written to the database,
never logged, and redacted from traces. Key names appear in traces; values never do.
See [CON-006](../constraints/CON-006-secrets.md).
