# OPS-002 — Anatomy of one day

**Status:** Accepted · Refined by [architecture](../architecture.md),
[architecture](../architecture.md), and
[OPS-006](OPS-006-completed-run-recovery.md)

```
nodetrust run --entity <id> --as-of <date>
```

One finite workflow per entity per day. Not one long-lived agent carrying a conversation
forward — bounded work, bounded budget, bounded state.

## Sequence

```
1. load_context        accepted facts, identifiers, watch targets, freshness state,
                       ambiguity/follow-up records, budget.
                       [Planner process, RLS-scoped read-only role]

2. plan_research       overdue targets + detected changes + open questions
                       → bounded, specific ResearchTasks.
                       Mostly rules; an LLM only for how to investigate ambiguity.

3. fetch_and_version   ── PRODUCER ──  time-gated adapters, preserve document
                       versions, diff against previous versions.

4. extract_claims      NER mentions (deterministic offsets) → typed claims with spans.
                       Deterministic parsers for structured records,
                       schema-constrained LLM for prose.

   ══════════ signed ClaimSet artifact written to disk ══════════

5. resolve_mentions    ── COMMITTER ── map mentions to entities.
                       merge | distinct | abstain. Abstain is an immutable decision.

6. reconcile           compare candidate claims to existing facts:
                       ├─ corroborates existing        → MAINTAIN
                       ├─ new, sufficient evidence     → CREATE
                       ├─ contradicts existing         → adjudicate
                       ├─ evidence of ending           → RETIRE
                       └─ unresolved + budget left     → targeted re-research (bounded)
                          unresolved + budget spent    → reject or abstain

7. policy_gate         deterministic accept | reject | abstain | follow_up;
                       no human-review queue in the MVP

8. commit              ONE transaction: fact versions + decision/follow-up events + outbox

9. project             outbox → Neo4j, idempotent

10. checkpoint         coverage, failures, costs, unresolved questions, yield updates;
                       archive + artifacts copied and verified on encrypted second medium;
                       atomic recovery manifest published, then mark completed
```

## The bounded loop

Step 6's re-research loop is the only cycle, and it is bounded by budget, not by the agent's
judgement. Budget exhaustion is a **normal recorded outcome**: the day records partial coverage,
open questions and an actionable next option; tomorrow's Planner sees any bounded follow-up. It is
not routed to a human queue. Silent truncation would corrupt coverage, which `PROFILE` reports to
the user.

## State carried through the graph

References, never payloads:

```
run_id · entity_id · sim_date · research_mode
document_version_ids[] · candidate_claim_ids[] · ambiguity_decision_ids[]
remaining_budget · source_check_results
```

Documents live in blob storage; the workflow carries ids. This keeps checkpoints small and
makes a resumed run cheap.

## Checkpointing

The artifact mailbox and PostgreSQL retain resumable state, but **a workflow checkpoint is not a
substitute for idempotent writes** — commit functions remain idempotent on semantic keys regardless.
Every retry receives a unique RunEnvelope linked to its predecessor. A run becomes completed only
after the OPS-006 recovery manifest is verified and atomically published.

## A day for many entities

Actor-per-entity, mailbox-leased on the Producer and advisory-locked inside Committer transactions,
bounded by semaphores in `concurrent` mode; seeded single-threaded order in `deterministic` mode.
See [ARC-005](../architecture.md).
