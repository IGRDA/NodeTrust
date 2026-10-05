# DB-003 — Database-enforced constraints

**Status:** Accepted · Refined by [architecture](../../docs/architecture.md) ·
*Define errors out of existence.*

Before writing a validation check, ask whether the database can make the bad state
unrepresentable instead. These are the cases where it can.

## Exclusion constraints

```sql
-- INV-021: belief periods for one fact never overlap
ALTER TABLE fact_versions ADD CONSTRAINT no_overlapping_belief
  EXCLUDE USING gist (
    fact_id WITH =,
    tstzrange(recorded_from, coalesce(recorded_to, 'infinity')) WITH &&
  );
```

This is the single most valuable constraint in the schema. Overlapping belief periods would
make every bitemporal query silently wrong, and no amount of application-level care would
reliably prevent them under concurrency.

## Check constraints

```sql
valid_period      CHECK (valid_to IS NULL OR valid_to >= valid_from)
recorded_period   CHECK (recorded_to IS NULL OR recorded_to >= recorded_from)
pct_range         CHECK (percentage IS NULL OR (percentage >= 0 AND percentage <= 100))
pct_unknown       CHECK (percentage IS NOT NULL OR percentage_unknown_reason IS NOT NULL)
date_unknown      CHECK (valid_from IS NOT NULL OR date_unknown_reason IS NOT NULL)
currency_iso      CHECK (currency IS NULL OR currency ~ '^[A-Z]{3}$')
span_order        CHECK (end_offset > start_offset)
retire_evidence   CHECK (status <> 'retired' OR retirement_evidence_id IS NOT NULL)
```

The `pct_unknown` and `date_unknown` pairs are how [CON-007](../../docs/constraints/CON-007-no-fabrication.md)
becomes structural: you may say "unknown", but you must say *why*, and you may not say "0".

## Foreign keys and uniqueness

```sql
fact_versions.evidence_ids           → evidence_spans (via junction, ON DELETE RESTRICT)
evidence_spans.document_version_id   → document_versions
UNIQUE (fact_id, version_no)
UNIQUE (entity_identifiers: namespace, value, jurisdiction)
PRIMARY KEY (document_versions: document_version_id)
UNIQUE (build_log: spec_id, commit)
```

Document capture IDs cover immutable content and retrieval provenance. Migration 0045
replaces uniqueness on `(document_id, sha256)` with a lookup index: fetching unchanged
bytes later must preserve the new observation without overwriting the first capture.
Identical bytes remain deduplicated by the content-addressed blob store.

`ON DELETE RESTRICT` on evidence is deliberate: ordinary deletion is impossible because a fact that
loses its evidence becomes unfalsifiable rather than merely unsupported. The only exception is the
governed `SECURITY DEFINER` workflow in [CON-008](../../docs/constraints/CON-008-evidence-deletion.md),
which must re-adjudicate dependencies and prove that no accepted fact still relies on the target
before removing law- or licence-prohibited content. There is no direct-DML or cascading-delete path.

## Row-level security

```sql
research_runs : role sees only its own rows      (progressive disclosure of traces)
claims        : role sees only assigned entities (progressive disclosure of work)
```

## What cannot be enforced here

Entailment, independence, source authority and resolution correctness are semantic. They live
in the commit functions (runtime) and in property tests. Every invariant file states which
level it reaches — and anything weaker than `database` needs a reason.
