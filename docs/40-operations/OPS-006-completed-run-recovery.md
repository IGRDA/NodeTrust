# OPS-006 — Completed-run recovery

**Spec:** OPS-006 · **Status:** Superseded by [OPS-007](OPS-007-gcs-primary-recovery.md) · **Owner:** `packages/storage` ·
**Enforced at:** database run-state transition + verified archive/manifest workflow + fault-injection
integration test · **ADR:** [architecture](../architecture.md)

**Depends on:** OPS-005, CON-002, CON-006, CTR-024, CTR-026 ·
**Behaviour:** BEH-035 · **Invariant:** INV-103

**Rationale:** “completed” must name a state recoverable from the accepted failure domain, not merely
a process that once exited successfully.

## Guarantee

The local MVP restores the most recent advertised completed run within one working day with zero
loss of its accepted facts and retained evidence. Incomplete work replays and never appears complete.
There is no uptime-percentage commitment.

The accepted failure domain covers process/container failure, PostgreSQL/Colima volume loss, and
primary-host-disk loss. A completed checkpoint therefore exists on a configured encrypted,
physically distinct second local medium. Same-disk paths, partitions and container volumes do not
qualify. Host preflight verifies distinct physical-store identities rather than trusting paths or
mount names. Any cloud target requires separate approval under CON-002.

## Completion preconditions

A transition from `checkpointing` to `completed` is permitted only when:

- the accepted transaction and outbox high-water mark are durable;
- all referenced documents, evidence, ClaimSets, response recordings, configs and trace summaries
  are immutable and digest-verifiable;
- a consistent PostgreSQL custom-format archive exists;
- a closed CTR-026 manifest names all required digests, versions, deletion manifests and the failure
  domain;
- the second-medium copy has been read back and verified; and
- the manifest was atomically published last and its directory synced.

Failure leaves the run non-complete with a typed reason and actionable next step. Only the
`SECURITY DEFINER` state-transition function may mark completion.

## Restore

The restore command must fail closed unless it can verify that the selected manifest is not
invalidated and can verify its encryption/medium identity, content-safe deletion-audit catalog,
archive, artifact set, schema/migration/config compatibility, and outbox position. It restores
PostgreSQL, restores immutable content, finalizes the checkpointed run, and rebuilds Neo4j from event
zero. A governed deletion purges affected old checkpoints and publishes a clean replacement; restore
must never materialize prohibited content. Neo4j backup is neither required nor authoritative.

An incomplete run uses its retained inputs to create a new replay RunEnvelope. Commit idempotency
prevents duplicate facts, decisions and outbox events.

## Operator grammar

The recovery surface is noninteractive and closed. These four forms are the complete grammar:

```text
nodetrust recovery checkpoint --run-id <uuid> --config-hash <sha256>
nodetrust recovery resume --run-id <uuid>
nodetrust recovery restore
nodetrust recovery drill --run-id <uuid> --config-hash <sha256> --fault <fault-id>
```

`<uuid>` is one canonical lowercase, hyphenated UUID. `<sha256>` is exactly 64 lowercase hexadecimal
characters. Options for one form may occur in any order, but each required option occurs exactly
once and no other option is accepted. The separate-token form shown above is the only option syntax;
`--option=value`, abbreviations, positional values and trailing arguments are rejected. In
particular, there is no checkpoint selector on `restore`: it always selects the newest valid,
non-invalidated, completely verified published manifest and fails closed if none qualifies.

The operations have these meanings:

| Operation | Result |
|---|---|
| `checkpoint` | Creates and mechanically verifies the checkpoint for the named authoritative run and config hash, publishes its manifest last, and only then completes the run. Repeating the same command is idempotent. |
| `resume` | Leaves the interrupted run non-complete and returns one new planned replay RunEnvelope whose predecessor is the named run. It performs no knowledge write. |
| `restore` | Restores the newest eligible checkpoint into the preconfigured empty destination, then rebuilds that destination's Neo4j projection from event `0` through the manifest high-water mark and verifies semantic equality. |
| `drill` | Injects exactly one accepted boundary, proves its boundary-specific safe state, executes the prescribed retry or replay, and records the recovery measurement. It is never enabled implicitly by another operation. |

Grammar and identifier validation occur before configuration is loaded or any storage, graph,
process, network or filesystem capability is invoked. Invalid input exits `2`. An operational
failure exits `1`; success exits `0`.

### Closed drill vocabulary

`<fault-id>` is exactly one of:

```text
after_claimset_publication
after_database_outbox_commit
during_archive_creation
during_second_medium_copy
after_manifest_publication
before_graph_projection_completion
```

No alias, case variant or additional injection point is accepted. Before manifest publication, a
drill proves that no manifest is selectable and the run is not completed. A fault after manifest
publication may leave that already verified manifest selectable, but the retry must re-verify it
before completing the run. A projection fault leaves PostgreSQL and the retained checkpoint
authoritative; retry always rebuilds the configured destination graph from event zero.

## Preconfigured capabilities, never command arguments

The CLI receives its authority from this exact environment contract. Empty or whitespace-only
values are missing. Secret-bearing values are resolved only when the selected operation needs them
and are never copied into output or child-process arguments.

| Name | Required for | Meaning |
|---|---|---|
| `NODETRUST_RECOVERY_DATABASE_URL` | all operations | Authoritative PostgreSQL connection URL. |
| `NODETRUST_RECOVERY_ARTIFACT_ROOT` | checkpoint, resume, drill | Authoritative immutable retained-artifact root. |
| `NODETRUST_RECOVERY_ROOT` | checkpoint, restore, drill | Mounted encrypted recovery-medium root. |
| `NODETRUST_RECOVERY_KEY_REFERENCE` | checkpoint, restore, drill | Opaque reference consumed by the host's configured unlock/key provider; never key material on argv. |
| `NODETRUST_RECOVERY_EXPECTED_MEDIUM_ID` | checkpoint, restore, drill | Non-secret pin for the intended recovery physical store. It is compared with, and cannot replace, the host observation. |
| `NODETRUST_RESTORE_DATABASE_URL` | restore and projection drill | Empty replacement PostgreSQL destination. |
| `NODETRUST_RESTORE_ARTIFACT_ROOT` | restore and projection drill | Empty replacement artifact destination. |
| `NODETRUST_RECOVERY_GRAPH_URI` | checkpoint, restore, drill | The one configured Neo4j destination or isolated verification endpoint. |
| `NODETRUST_RECOVERY_GRAPH_USERNAME` | checkpoint, restore, drill | Graph credential identity. |
| `NODETRUST_RECOVERY_GRAPH_PASSWORD` | checkpoint, restore, drill | Graph credential secret. |
| `NODETRUST_RECOVERY_GRAPH_DATABASE` | checkpoint, restore, drill | Destination Neo4j database. |
| `NODETRUST_RECOVERY_GRAPH_PROJECTION` | checkpoint, restore, drill | Destination projection/checkpoint namespace. |

The configuration names a destination capability; it does not authorize arbitrary URLs or paths
from a command. PostgreSQL credentials, graph credentials and the key reference may instead be
injected by a local secret provider into the same named variables. Neither mode changes the command
grammar.

The expected medium id and key reference are authorization inputs, not recovery evidence. The
storage boundary must still obtain physical-store identity, encryption status, free space and copy
read-back from the host and medium. It compares the observed recovery identity with the configured
pin and compares the current primary or replacement destination with that observation. A boolean
such as `--encrypted`, a caller-supplied physical-store assertion, a path comparison or a surviving
historical primary-disk id can never satisfy preflight. Restore probes the replacement primary that
exists now; loss of the historical primary therefore does not make honest recovery impossible.

## Typed JSON and recovery evidence

Every successful recovery command writes exactly one newline-terminated, canonical JSON object to
stdout and nothing to stderr:

```json
{"operation":"resume","result":{"attempt_number":2,"execution_mode":"replay","interrupted_run_id":"10000000-0000-4000-8000-000000000001","replay_run_id":"20000000-0000-4000-8000-000000000002","state":"planned"},"schema_version":"1.0.0","status":"succeeded","type":"recovery_result"}
```

The five top-level fields are closed. `operation` is one of `checkpoint`, `resume`, `restore` or
`drill`. `result` is also closed for the selected operation:

- `checkpoint`: `run_id`, `checkpoint_id`, `run_state` (`completed`) and `measurement`.
- `resume`: `interrupted_run_id`, `replay_run_id`, `attempt_number`, `state` (`planned`) and
  `execution_mode` (`replay`).
- `restore`: `run_id`, `checkpoint_id`, `run_state` (`completed`) and `measurement`.
- `drill`: `run_id`, `fault`, `outcome` (`passed`), `recovery_action`,
  `checkpoint_selectable_after_fault`, `run_completed_after_fault`, `retry_succeeded`, and
  `measurement`.

A checkpoint or restore `measurement` is the closed object below. A drill uses the same shape. When
its injected boundary intentionally precedes a measurable artifact, the affected digest or graph
field is `null` and `unavailable_reason` names that boundary; it is never filled with an empty value,
zero or a guess.

```json
{
  "archive_digest": "<64 lowercase hex or null>",
  "artifact_root_digest": "<64 lowercase hex or null>",
  "deletion_catalog_digest": "<64 lowercase hex or null>",
  "elapsed_ms": 0,
  "fact_evidence_digests_verified": true,
  "finished_at": "<UTC RFC 3339 timestamp>",
  "graph_semantic_equality_verified": true,
  "graph_start_event_id": 0,
  "graph_through_event_id": 0,
  "manifest_digest": "<64 lowercase hex or null>",
  "outbox_high_water_mark": 0,
  "quadrant": "②",
  "started_at": "<UTC RFC 3339 timestamp>",
  "tier": "T0",
  "unavailable_reason": null
}
```

`elapsed_ms` is a non-negative integer; `finished_at` is not before `started_at`.
For normal checkpoint and restore results every digest is present, verification booleans are true,
the graph starts at `0`, its through-event id equals the outbox high-water mark, and
`unavailable_reason` is `null`. Event ids and the high-water mark are then non-negative integers. A
drill may use null digest, verification, high-water-mark or graph values when the injected boundary
precedes that observation, with the exact injected fault id as `unavailable_reason`; it never uses a
false claim as a substitute for an unavailable measurement. Its explicit safe-state booleans must
still match the observed boundary. These fields are retainable T0, quadrant ② evidence rather than
a prose assertion of recovery.

The drill recovery actions and safe state are also closed:

| Fault | `recovery_action` | Selectable after fault | Completed after fault |
|---|---|---:|---:|
| `after_claimset_publication` | `resume_replay` | false | false |
| `after_database_outbox_commit` | `retry_checkpoint` | false | false |
| `during_archive_creation` | `retry_checkpoint` | false | false |
| `during_second_medium_copy` | `retry_checkpoint` | false | false |
| `after_manifest_publication` | `reverify_checkpoint` | true | false |
| `before_graph_projection_completion` | `rebuild_graph_from_event_zero` | true | true |

`retry_succeeded` is true only after the named recovery action finishes and its postconditions are
verified. It is never pre-filled from the requested fault id.

Every failure writes exactly one newline-terminated canonical JSON object to stderr and nothing to
stdout:

```json
{"error":{"actionable_options":[],"code":"RECOVERY_USAGE_INVALID","message":"invalid recovery command","next_action":"use one documented recovery form"},"operation":null,"schema_version":"1.0.0","status":"failed","type":"recovery_error"}
```

The top-level object and nested `error` object are closed. `operation` is null if grammar validation
could not select one; otherwise it is the selected operation. Usage failures use
`RECOVERY_USAGE_INVALID`; operational failures preserve the storage or graph boundary's stable
error code. `message`, `next_action` and every string in `actionable_options` are bounded and
credential-safe. They must not contain a database URL, password, key/reference value, graph URI,
configured root, absolute path, environment value, raw third-party exception or command output.

This deliberately small surface has a cost: operators must configure and validate recovery and
destination capabilities before invoking it, so there is no convenient prompt or ad-hoc destination
flag. The benefit is material. Automation is reproducible, secrets do not leak through shell
history/process listings, restore cannot be redirected to an arbitrary target, and a caller cannot
turn a claimed medium identity or `encrypted=true` argument into recovery evidence.

## Verification

Fault injection is mandatory after ClaimSet publication, after database/outbox commit, during
archive creation, during second-medium copy, after manifest publication, and before graph projection
completion. Each recovery drill records RPO/RTO, fact/evidence/artifact digest verification and
semantic graph equality as tier T0, quadrant ② measures.
