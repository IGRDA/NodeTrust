# Behaviour specifications

Gherkin, one file per `BEH-*`. Executable via `pytest-bdd`; scenarios tagged `@ui` run through
Playwright with video recording retained as the artifact.

**Written from the domain spec, not from the implementation.** A scenario that reads like a
description of the code is a tautology and proves nothing.

## Register

| ID | Feature | Spec | Owner |
|---|---|---|---|
| BEH-001 | Placeholder entities participate without being named | DOM-001 | resolution |
| BEH-002 | Predicate qualifiers are required and typed | DOM-002 | domain |
| **BEH-003** | **Change asymmetry: create, maintain, retire** | DOM-003 | adjudication |
| BEH-004 | Belief periods never overlap | DOM-003 | storage |
| BEH-005 | Corrections open a new belief period, never overwrite | DOM-003 | storage |
| **BEH-006** | **No fact without an entailed span** | DOM-004 | adjudication |
| BEH-007 | Translation provenance and dual-form judging | DOM-004 | extraction |
| **BEH-010** | **Exposure is an interval with a derivation path** | DOM-005 | domain |
| BEH-011 | Risk topic propagation is predicate-specific | DOM-005 | domain |
| BEH-012 | Exposure recomputes when the chain changes | DOM-005 | domain |
| BEH-013 | Aliases across scripts resolve to one entity | DOM-006 | resolution |
| BEH-014 | Similar names are not merged | DOM-006 | resolution |
| BEH-015 | Abstain is recorded and reviewable | DOM-006 | resolution |
| BEH-016 | Placeholder promotion is an evidenced merge | DOM-006 | resolution |
| BEH-020 | PROFILE returns coverage, not just facts | DOM-007 | api |
| BEH-021 | PATH reports its weakest hop | DOM-007 | api |
| BEH-022 | SCREEN returns unresolved rows rather than dropping them | DOM-007 | api |
| BEH-023 | DELTA distinguishes source change from interpretation change | DOM-007 | api |
| BEH-024 | ASK cites fact ids and asserts nothing beyond the graph | DOM-007 | api |
| BEH-025 | `@ui` The as_of scrubber toggles world time and belief time | ARC-007 | web |
| BEH-026 | `@ui` Selecting an exposure topic renders its derivation path | ARC-007 | web |
| BEH-027 | `@ui` Intervals render as bands with unknown segments marked | ARC-007 | web |
| BEH-030 | A budget-exhausted day completes and reports coverage | OPS-004 | orchestration |
| BEH-031 | A demoted watch target can revive | OPS-001 | maintainer |
| BEH-032 | A time-gated adapter refuses a future document | EVAL-003 | sources |
| BEH-033 | A ClaimSet is authenticated before its payload is parsed | ARC-010 / ADR-0052 | orchestration |
| BEH-034 | Capture and replay have equal semantic identity and distinct run envelopes | EVAL-012 | simulation |
| BEH-035 | A completed run restores; an interrupted run replays | OPS-006 | storage |
| BEH-036 | PROFILE traverses every statement to the exact evidence span | DOM-007 | web |
| BEH-037 | Every document enters through the Source port | ARC-010 / ADR-0035 | sources |
| BEH-038 | DELTA history distinguishes effective, discovery and interpretation change | DOM-007 | web |
| BEH-039 | Search finds a company by legal, trade and former name, and abstains rather than guessing | DOM-006, DOM-007 | storage, api, web |
| BEH-040 | Graph exploration: expand a node, select an edge, reach its evidence span | DOM-007, ARC-007 | storage, api, web |
| BEH-041 | Search returns companies and people, grouped by entity kind, each addable to the canvas | DOM-001, DOM-006, DOM-007 | storage, api, web |
| BEH-042 | Every drawn arrow carries a readable registry relationship label and reaches its evidence | DOM-002, DOM-007, ARC-007 | storage, api, web |
| BEH-043 | A designation is attached only where a stable identifier confirms identity; a name-only overlap is shown as an unresolved candidate | DOM-004, DOM-006 | sources, resolution, web |
| BEH-044 | A researched name becomes committed facts carrying claim, decision and run identity | DOM-004, DOM-007, ARC-002 | worker, orchestration, storage |
| BEH-045 | An unresolvable name completes with an explicit not-found outcome and commits nothing | DOM-006 | worker, cli |
| BEH-046 | A prose claim is independently judged through the real process boundary before commit | ADR-0066, ADR-0038 | worker |
| BEH-047 | Two corpus snapshots yield a positive-evidence delta and tagged richness report | DOM-003, EVAL-002 | storage |
| BEH-048 | One real analyst workflow reaches every query, temporal and cited-export surface | DOM-007, ARC-007 | web |
| BEH-049 | A completed run's traces feed attributable public and aggregate sealed evaluation | ARC-006, EVAL-010 | evals |
| BEH-050 | A bounded company-brain cycle diagnoses and proposes without mutating system or evaluator | PRO-003, OPS-002 | maintainer |

The Gherkin files currently present in this directory are the executable behavioural contracts,
including BEH-033 through BEH-038. Register entries without a corresponding file remain specified
in their linked domain document until their owning milestone adds an executable scenario. A new
scenario still requires independent test authorship and recorded red proof under PRO-001.
