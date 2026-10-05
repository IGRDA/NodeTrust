# experiments

Run configurations, analysis notebooks and result exports. The registry itself lives in
Postgres (see [evaluation documentation](../docs/evaluation.md)); this
directory holds the inputs and the human-readable outputs.

```
experiments/
├── configs/         versioned JSON configurations; canonical projections hashed into config_hash
├── scenarios/       simulation scenarios (which entities, which days, which injections)
├── notebooks/       analysis
└── results/         private local exports (ignored); only release-ratchets.json is versioned
```

## The axes

A configuration varies exactly these, and every one of them is part of the hash:

| Axis | Values |
|---|---|
| orchestrator adapter | blackboard · crew · deep-agent |
| research adapter | langgraph · gpt-researcher · cli-harness |
| model assignment | per role, per provider |
| source set | which adapters are enabled |
| dataset / scenario | which entities, which days, which injections |
| prompt version | per role |
| policy version | adjudication thresholds and bars |
| code commit | git sha |
| seed | integer |

**Change one axis at a time.** A comparison that moves two axes measures neither.
