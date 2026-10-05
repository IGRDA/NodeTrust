# apps/cli

`nodetrust` — the operator surface.

```
nodetrust run --entity <id> --as-of <date>        one day, one entity
nodetrust replay --scenario <id> --days 30        deterministic simulated month
nodetrust experiment run --config <file>          one registry-recorded configuration
nodetrust experiment diff <run-a> <run-b>         which axis changed, and what it did
nodetrust eval score <run-artifact>               calls the SEALED repo; returns
                                                  aggregate metrics + failure categories
nodetrust graph rebuild                           reproject Neo4j from event 0
nodetrust facts explain <fact-id>                 evidence, decisions, versions, causes
nodetrust recovery checkpoint --run-id <uuid> --config-hash <sha256>
nodetrust recovery resume --run-id <uuid>
nodetrust recovery restore
nodetrust recovery drill --run-id <uuid> --config-hash <sha256> --fault <fault-id>
```

The recovery grammar is closed: authority, ADC-backed GCS target identity, storage roots and restore
destinations come only from the OPS-007 `NODETRUST_*` environment contract. Recovery emits
one canonical, credential-safe `recovery_result` or `recovery_error` JSON object. Invalid grammar
must be rejected before any configured capability is resolved.

`eval score` is the **only** interface to `../NodeTrust-eval-sealed`. It returns aggregates
and failure categories, never per-item expected values. See
[EVAL-004](../../docs/evaluation.md).
