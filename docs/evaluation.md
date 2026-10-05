# Evaluation

Public evaluation code lives in `packages/evals`; workbench checks are in
`nodetrust_evals.workbench`. Run `uv run pytest packages/evals` for its tests.
Hidden labels remain outside this repository. The CLI's `nodetrust eval score` boundary returns
aggregate results without exposing them.

## Workbench

The Evaluations page compares research and Company Brain runs using their frozen configuration
and durable event stream. Results persist under `NODETRUST_WORKBENCH_ROOT` and can be exported
to Langfuse. Process checks cover source scope, document limits, provenance links, ordered events,
and preview isolation. Passing these checks does not establish factual correctness.

An independent provider can judge evidence support, completeness, uncertainty, strategy, and task
completion. Each rubric uses 0–4 anchors, cites event IDs, and permits “unable to grade.” Scores
are advisory. `calibrate_judge` reports agreement against reviewed cases; the UI never promotes
judge scores into a correctness gate automatically.

## Test data

`generate_cases(seed, families)` generates reproducible source documents, explicit synthetic
truth, and questions in 16 classes. Families stay together across development, validation and test
splits. These are public development cases, never hidden benchmarks.

`inverse_cases(records, provenance=...)` derives questions from evidence-linked structured source
records. Production-derived cases measure retrieval fidelity, not correctness: accepted production
facts cannot become their own gold labels. `retrieval_score` measures precision and recall against
expected evidence IDs. Content-hash datasets before comparing experiments.

## Interpretation

- Tag scores with a tier and evaluation quadrant; report sample counts and evaluator version.
- Change one model, source policy or strategy at a time when attributing a result difference.
- Keep model judgments separate from deterministic checks and reviewed ground truth.
- Record failures and abstentions. Missing services and unavailable judges are not passing results.
- Version rubric and scoring changes explicitly; maintenance agents cannot change evaluators.
