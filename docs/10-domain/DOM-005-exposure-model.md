# DOM-005 — Exposure model

**Status:** Accepted · **ADR:** [architecture](../architecture.md)

## Computed, never stored

Exposure is a **function of the graph at an `as_of`**, not a column. Storing it would make it
stale, unexplainable, and impossible to recompute under a corrected ownership chain.

```
exposure(entity, topic, as_of) → { lower, upper, derivation_path, unknown_segments }
```

## Why an interval

An exposure range such as `28–100%` expresses the
correct representation of a chain with unknown segments.

```
State Council PRC ──100%──▶ COFCO ──?%──▶ Chinatex ──60%──▶ Chinatex Apparel

lower bound: assume every unknown segment is 0%   → 0%   (path does not carry)
upper bound: assume every unknown segment is 100% → 60%  (path carries fully)
```

With a partially known chain the two bounds diverge, and **the width of the interval is the
honest statement of what we do not know**. Collapsing it to a point estimate — an average, a
"confidence-weighted" number — manufactures certainty the evidence does not support, which
is precisely what thesis T2 exists to prevent.

A `SCREEN` result ranks by `upper` (what could be true, for triage) and displays both.

## The 50% rule as computable truth

OFAC's aggregation principle: an entity owned **50% or more in aggregate**, directly or
indirectly, by one or more blocked persons is itself blocked — whether or not it appears on
any list.

This matters far beyond the product: it is **derivable**, which makes it evaluation tier T1.
Given a recorded ownership graph, the blocked-by-aggregation set can be *computed* and
compared against what the system asserts. No labels required. See
[EVAL-001](../evaluation.md).

Computation rules:
- Aggregate across **all** paths from blocked persons, not the maximum single path.
- A blocked intermediary blocks everything it owns ≥50%, transitively.
- Unknown segments produce an interval; if `lower ≥ 50%` the conclusion is firm, if
  `upper < 50%` the negative is firm, otherwise the result is `indeterminate` — a first-class
  answer, not a failure.
- Recursive CTE in Postgres is the reference implementation; the Neo4j version must agree.
  Disagreement between them is a defect, checked by `INV-041`.

## Risk topics

A hierarchical controlled vocabulary:

```
CHINA-FORCED-LABOR
  ├── CHINA-FORCED-LABOR/XINJIANG-COTTON
  ├── CHINA-FORCED-LABOR/XINJIANG-AGRICULTURE
  └── CHINA-FORCED-LABOR/XINJIANG-ELECTRONICS
RUSSIA-MEU
BELARUS-MEU
CYBER
DRUG-TRAFFICKING
...
```

Each topic declares: which authorities define it, which predicates propagate it, and whether
propagation is ownership-based, control-based or commercial. Exposure to a parent topic is
the union of its children.

**Propagation is predicate-specific.** Ownership propagates by percentage. Control propagates
fully or not at all. Commercial relationships (supplier, customer) do **not** propagate
automatically — they raise exposure of a different, weaker kind, recorded separately.

## Derivation path is mandatory

Every exposure result returns the ordered chain of `fact_id`s and `evidence_id`s that
produced it. In the UI, selecting an exposure topic drops that chain onto the canvas — the
path inspection interaction. An exposure number without its path is incomplete and
the API contract makes it unrepresentable: `derivation_path` is a required field.

## What exposure is not

It is **not a score of how bad an entity is**. It is a statement about connectivity to a
defined risk topic through evidenced relationships, at a point in time. Outputs are decision
*support*; the system never renders a compliance decision. See [CON-005](../constraints/CON-005-decision-support-only.md).

**Contract:** [`contracts/schema/exposure.schema.json`](../../contracts/schema/exposure.schema.json)
**Behaviour:** `BEH-010`, `BEH-011`, `BEH-012`
**Invariants:** `INV-040` … `INV-044`
