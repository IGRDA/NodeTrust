# CON-005 — Decision support, never automated decisions

**Status:** Binding · **Enforced at:** Product + API contract

## Rule
NodeTrust produces **evidence, relationships and exposure calculations**. It does not render
compliance decisions, does not instruct anyone to block a transaction, and does not label a
party as sanctioned unless a named authority has done so.

## Concretely
- Exposure is a statement about **connectivity to a defined risk topic through evidenced
  relationships at a point in time**. It is not a judgement about an entity.
- Regulatory status is always attributed to the authority and the list that carries it.
- Every output carries its derivation path and its coverage statement — including what was
  not checked.
- Intervals are never collapsed to a point for presentation. `28-100%` means what it says.

## Why this is in the constraint register
An interval-valued, path-carrying, coverage-declaring output is harder to build than a score.
This constraint is the reason it is built that way, and it is what stops the interval being
"simplified" later by someone who finds it inconvenient.
