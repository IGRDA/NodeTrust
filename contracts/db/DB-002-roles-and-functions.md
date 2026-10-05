# DB-002 — Roles and commit functions

**Status:** Accepted · See [OPS-003](../../docs/40-operations/OPS-003-permissions.md),
[architecture](../../docs/architecture.md), and
[architecture](../../docs/architecture.md).

## Roles

| Role | Grants |
|---|---|
| `nodetrust_planner` | `SELECT` on the RLS-scoped planning views only. No table DML and no fetched-content tables. |
| `nodetrust_committer` | `SELECT` on the read set; `EXECUTE` on the four commit functions. **No table DML on facts.** |
| `nodetrust_projector` | `SELECT` on `outbox_events`; `EXECUTE` on `mark_projected`. |
| `nodetrust_api` | `SELECT` on the accepted query/run/ambiguity read set. No write functions in the MVP. |
| `nodetrust_judge` | `SELECT` on the eval read set. No write path into what it measures. |
| Researcher / Extractor / Signer | **No role. No connection string is provisioned.** |

## Commit functions — `SECURITY DEFINER`

```
commit_claimset(commit_batch jsonb) → commit_result
retire_fact(fact_id uuid, evidence jsonb) → fact_version
resolve_entity(left_id uuid, right_id uuid, decision jsonb) → resolution_decision
record_follow_up(decision jsonb, task jsonb) → research_task
mark_projected(event_id bigint) → void
```

### Binding `CommitBatch` boundary

The Producer signs and publishes the CTR-007 `ClaimSet`; the Committer verifies that envelope before
assembling a separate `CommitBatch`. Assembly happens on the Committer side only. It pairs the
verified, unchanged signed ClaimSet with retained Source records, full DocumentVersions,
adjudication-owned judged evidence, decisions, candidate fact projections, follow-up tasks, and run
lineage; it neither adds fields to nor changes the Producer-signed ClaimSet.

<!-- db-002-commit-boundary-v1 -->
```json
{
  "version": "1.0.0",
  "commit_function": "commit_claimset(jsonb)",
  "argument_name": "commit_batch",
  "argument_type": "CommitBatch",
  "distinct_from": "CTR-007 ClaimSet",
  "additional_properties": false,
  "required": [
    "signed_claimset",
    "source_records",
    "document_versions",
    "judged_evidence",
    "decision_events",
    "fact_projections",
    "follow_up_tasks",
    "run_state"
  ],
  "components": {
    "signed_claimset": {
      "contract": "CTR-007"
    },
    "source_records": {
      "contract": "CTR-023"
    },
    "document_versions": {
      "contract": "CTR-022"
    },
    "judged_evidence": {
      "contract": "evidence.schema.json"
    },
    "decision_events": {
      "contract": "CTR-011"
    },
    "fact_projections": {
      "contract": "fact.schema.json"
    },
    "follow_up_tasks": {
      "contract": "research_task.schema.json"
    },
    "run_state": {
      "contract": "CTR-024"
    }
  },
  "rules": [
    "one-decision-per-claim",
    "accepted-fact-refs-equal-fact-projections",
    "non-accept-writes-no-facts",
    "follow-up-refs-equal-follow-up-tasks",
    "run-config-lineage-equal",
    "fact-and-outbox-atomic",
    "signed-proposal-judged-evidence-bijection",
    "source-document-evidence-lineage"
  ],
  "planner_role": "nodetrust_planner",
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
  "unresolved_subjects": "excluded",
  "planner_views": [
    {
      "name": "planner_run_status",
      "scope": "role"
    },
    {
      "name": "planner_claim_status",
      "scope": "assigned_resolved_subject"
    }
  ]
}
```

The manifest is binding. `additional_properties: false` means SQL rejects an unknown top-level
`CommitBatch` key before any side effect; each component remains closed by its named contract. SQL
also distrusts the Committer's assembly and revalidates every cross-component rule: exactly one
DecisionEvent maps to each signed claim, accepted fact references equal the supplied fact
projections, follow-up references equal the supplied tasks, and run/config lineage agrees across
the batch. Every signed EvidenceSpanProposal maps to exactly one judged EvidenceSpan with identical
span identity and Producer provenance, and every evidence path closes through the supplied full
DocumentVersion to its supplied accepted Source record. The function rejects missing, duplicate,
additional, or mismatched lineage records before any write. A non-accept decision writes no fact.
The function writes retained sources and documents, judged evidence, decisions, accepted facts,
follow-ups, and their outbox events atomically, or rolls the entire batch back.

`commit_claimset` records immutable accept/reject/abstain/follow-up DecisionEvents and writes facts
only for accepted decisions. `record_follow_up` is a Committer-side operation exposed to the Planner
only through its RLS read view. Human review submission functions are outside the MVP.

## Planner planning views

The only planning views granted to `nodetrust_planner` are `planner_run_status`, scoped by the
invoking database role, and `planner_claim_status`, scoped to that role's assigned, resolved
subjects. The role receives `SELECT` on those views only and no permission on their underlying
relations. PostgreSQL `security_invoker` views require the invoker to hold the underlying-relation
permissions, so these views instead use `security_invoker = false` and are owned by the dedicated
`nodetrust_planner_view_owner`. That owner is `NOLOGIN NOBYPASSRLS`; each underlying relation has
row-level security enabled and forced, and each view is created with `security_barrier = true`.

The forced RLS predicate compares the authenticated `session_user` directly with the DB-maintained
`planner_principal` column. `session_user` remains the connection's authenticated principal and a
non-superuser cannot change it, including after `SET ROLE`. Caller-mutable settings, including
custom GUC values read through `current_setting`, are never authorization inputs. A claim with an
unresolved subject is excluded: a missing resolved subject is never treated as a wildcard and
cannot establish the subject-scoped read predicate.

## What every commit function enforces, inside the transaction

1. Every accepted fact has ≥1 evidence span with verdict `entailed`.
2. The judge **provider** differs from the extractor provider for that claim (`INV-030`).
3. No overlapping belief periods (also an exclusion constraint — belt and braces, deliberately).
4. `valid_to` is null or ≥ `valid_from`.
5. Ownership percentage in `[0,100]`, or null **with** `percentage_unknown_reason`.
6. `RETIRE` carries a `retirement_evidence_id` that is not an absence observation.
7. A transaction with `status != completed` produces no ownership relationship (`INV-014`).
8. An `outbox_events` row is written in the same transaction.
9. Idempotent on `(semantic_artifact_digest, semantic_claim_key)`; a replay's new `run_id` cannot
   create duplicate facts.

**No bypass exists, including for tests.** Tests exercise the same functions — a test-only
write path would be a hole in the security property and would let tests pass against states
production cannot reach.
