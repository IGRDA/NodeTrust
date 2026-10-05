# evals

The public evaluation layer: invariant checks, metamorphic testing, entailment judging, and the dev-set runner. The sealed half lives in a separate repository.

## Owns
- T0 invariant checks and metamorphic perturbation harness
- T1 derivable checks (50%-rule closure recomputation)
- Entailment judge harness
- **The inverse-path generator**: seeds -> cases across all 16 question classes, with
  seed_provenance labelling (synthetic | external | production)
- **Deterministic trace assertions** (EVAL-010) — including the unsourced-knowledge detector
- The calibrated strategy rubric (non-gating, calibration required before any score is quoted)
- Public dev-set runner and regression corpus (every past failure becomes a case)
- Metric computation per EVAL-002, tagged with tier AND quadrant

## Does not own
- Containing gold labels or held-out entities. Those live in ../NodeTrust-eval-sealed.
- Changing evaluator behavior without explicit versioning and review.
- Computing a correctness metric over `production`-seeded inverse-path cases. Those measure
  retrieval fidelity only — seeded from facts we accepted, they would reward being
  confidently wrong (INV-100).
- Reporting a strategy-rubric score before the rubric has been calibrated against quadrant-①
  cases (INV-101).
