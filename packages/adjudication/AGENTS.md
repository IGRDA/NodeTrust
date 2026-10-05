# adjudication

Reconciliation and the policy gate. The only component that turns claims into accepted facts.

## Owns
- Comparison of candidate claims against existing facts
- Entailment verdicts (judge provider, never equal to the extractor provider)
- Independence-aware corroboration
- Asymmetric bars: CREATE / MAINTAIN / RETIRE
- Deterministic `accept`, `reject`, `abstain`, or bounded `follow_up`; then call the commit function

## Does not own
- Fetching or searching anything. The Committer may reach allowlisted judge-model endpoints only.
- Accepting a fact without an entailed evidence span.
- Retiring a fact on absence of evidence.
- Routing an MVP ambiguity to a human-review queue or waiting for human input.

Every claim receives one immutable DecisionEvent. `reject`, `abstain`, and `follow_up` mutate no
accepted fact. A follow-up emits a bounded ResearchTask for the Planner; adjudication never invokes a
Source adapter itself. Extractor and judge **providers** must differ, not merely their model IDs.
