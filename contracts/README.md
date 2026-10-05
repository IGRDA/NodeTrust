# contracts

**Binding.** If code and contract disagree, the contract is right and the code is a bug.

```
contracts/
├── schema/       JSON Schema — the SINGLE source of truth for data shapes.
│                 Pydantic v2 and TypeScript types are GENERATED from these.
├── features/     Gherkin, one file per BEH-* id. Executable via pytest-bdd
│                 (and Playwright for @ui scenarios).
├── invariants/   One file per INV-* id. Each states WHERE it is enforced.
└── db/           Table map, roles, commit functions, constraint list.
```

## The rule that makes DRY survive a language boundary

Never hand-write a type that a schema already describes. Change the schema, regenerate.
CI fails if generated code has drifted.

## Enforcement strength — always state it

Every invariant declares where it is enforced, and the strongest available level is required:

| Level | Meaning | Can it be violated? |
|---|---|---|
| **database** | Constraint, exclusion constraint, or inside a `SECURITY DEFINER` function | No — the state is unrepresentable |
| **runtime** | `icontract` pre/post/invariant, Pydantic boundary validation | Yes, if the code is wrong |
| **property** | Hypothesis test over generated inputs | Yes, in production |

*Define errors out of existence.* Before writing a check, ask whether the database could make
the bad state impossible instead.

## Schemas

| Schema | Spec | Purpose |
|---|---|---|
| `entity.schema.json` | CTR-001 | Company, Person, identifier nodes, identity state |
| `alias.schema.json` | CTR-002 | Script/language-tagged names, transliteration keys |
| `predicate.schema.json` | CTR-003 | Predicate definitions, qualifiers, authority, bars |
| `claim.schema.json` | CTR-004 | What a source asserts |
| `fact.schema.json` | CTR-005 | What we accept — bitemporal, versioned |
| `evidence.schema.json` | CTR-006 | Document versions, spans, translation provenance |
| `claimset.schema.json` | CTR-007 | The Producer → Committer artifact |
| `research_task.schema.json` | CTR-008 | Research port input |
| `evidence_pack.schema.json` | CTR-009 | Research port output |
| `resolution_decision.schema.json` | CTR-010 | merge / distinct / abstain |
| `decision_event.schema.json` | CTR-011 | Adjudication outcome |
| `review_case.schema.json` | CTR-012 | Ambiguity routed for adjudication |
| `exposure.schema.json` | CTR-013 | Interval + derivation path |
| `watch_target.schema.json` | CTR-014 | Source with yield score |
| `run_config.schema.json` | CTR-015 | Every axis; content-hashed |
| `run_metrics.schema.json` | CTR-016 | Metrics with tier and dataset version |
### Accepted contract work units

The following IDs and owner scopes were human-approved on 2026-09-08. Their requirements are
accepted; the implementation column reflects the current red/green state. An accepted ID is not
permission to hand-write an application type while its schema is pending.

| ID | Schema | Binding purpose | Owner | Enforced at | Implementation |
|---|---|---|---|---|---|
| CTR-017 | `query_profile.schema.json` | PROFILE temporal request, facts, unknowns, coverage, citation references | `contracts/schema` | JSON Schema at API/CLI boundary + generated-type drift gate | implemented for MIL-1 |
| CTR-018 | `query_path.schema.json` | PATH temporal request, ordered hops, interval-safe exposure derivation, weakest hop, ambiguity/cycle outcome | `contracts/schema` | JSON Schema at API/CLI boundary + generated-type drift gate | implemented for MIL-6; configured Postgres acceptance is retained |
| CTR-019 | `query_screen.schema.json` | SCREEN input rows, resolution/outcome, coverage and citations | `contracts/schema` | JSON Schema at API/CLI boundary + generated-type drift gate | implemented for MIL-6; configured Postgres acceptance is retained |
| CTR-020 | `query_delta.schema.json` | DELTA interval/view, change cause, coverage, no-supported-change | `contracts/schema` | JSON Schema at API/CLI boundary + generated-type drift gate | implemented for MIL-1; seven-day TIME remains MIL-2 |
| CTR-021 | `query_ask.schema.json` | ASK assertions/citations or explicit abstention and missing knowledge | `contracts/schema` | JSON Schema at API/CLI boundary + generated-type drift gate | implemented for MIL-6; configured Postgres acceptance is retained |
| CTR-022 | `document_version.schema.json` | Immutable source document version, content address, retrieval context and four clocks | `contracts/schema` | closed JSON Schema + Source-port digest/immutability checks | implemented |
| CTR-023 | `source.schema.json` | Source eligibility, predicate authority, independence, licence and validity | `contracts/schema` | closed JSON Schema + Source policy gate | implemented |
| CTR-024 | `run_envelope.schema.json` | Unique attempt envelope, semantic projection/digest, state and replay lineage | `contracts/schema` | closed JSON Schema + EVAL-012 runtime/property gate | implemented; retained recovery/operator evidence remains a release task |
| CTR-025 | `outbox_event.schema.json` | Ordered idempotent event and projection checkpoint | `contracts/schema` | closed JSON Schema + database transaction/uniqueness | implemented |
| CTR-026 | `recovery_checkpoint.schema.json` | Archive/artifact manifest, failure domain and verification result | `contracts/schema` | closed JSON Schema + OPS-006 completion transition | implemented; retained recovery/operator evidence remains a release task |
| CTR-027 | `deletion_audit.schema.json` | Authority, dependency re-decision and content-safe deletion proof | `contracts/schema` | closed JSON Schema + CON-008 privileged workflow | implemented; privileged workflow is integration-verified |
| CTR-028 | `world_clock.schema.json` | Live/replay/synthetic time, as-of, seed and provenance | `contracts/schema` | closed JSON Schema + WorldClock runtime invariant | implemented |
| CTR-029 | `model_assignment.schema.json` | Role/provider/model/version/prompt/parameters with no silent fallback | `contracts/schema` | closed JSON Schema + model-port runtime checks | implemented |
| CTR-030 | `mention.schema.json` | Deterministic offsets, language/script and candidate entity kind | `contracts/schema` | closed JSON Schema + extraction offset checks | implemented |
| CTR-031 | `day_plan.schema.json` | Bounded actor-owned DayPlan/DayResult and completion state | `contracts/schema` | closed JSON Schema + orchestration state machine | implemented |
| CTR-032 | `sim_scenario.schema.json` | One-day synthetic world, snapshot/seed provenance and isolated labels | `contracts/schema` | closed JSON Schema + simulation loader/isolation tests | implemented |
| CTR-033 | `trace_summary.schema.json` | Role-scoped, secret-redacted, run-linked and cost-tagged trace summary | `contracts/schema` | closed JSON Schema + observability redaction checks | implemented |
| CTR-034 | `citation_chain.schema.json` | Assertion → fact → decision → claim → span → document → source → run | `contracts/schema` | closed JSON Schema + referential traversal test | implemented for MIL-1 provenance and retained content |
| CTR-035 | `m1_artifact_assembly_bundle.schema.json` | Completed-run, bounded public evaluation assembly snapshot | `contracts/schema` | closed JSON Schema + API/storage boundary tests | implemented; assembly is available without sealed-evaluator access |
| CTR-036 | `query_search.schema.json` | Name query to ranked entity matches, with an explicit `no_match` outcome | `contracts/schema` | closed JSON Schema + required `evidence_id` on every match | accepted 2026-09-10; owned by `003` |
| CTR-037 | `query_neighborhood.schema.json` | Bounded ego-network: nodes, directed typed edges, per-edge evidence, explicit truncation | `contracts/schema` | closed JSON Schema + `oneOf(percentage, percentage_unknown_reason)` | accepted 2026-09-10; owned by `003` |
| CTR-038 | `query_entity_properties.schema.json` | Entity inspector payload: properties, category-grouped connections, designations, citations, belief history | `contracts/schema` | closed JSON Schema + required evidence reference on every value | accepted 2026-09-10; owned by `004` |
| CTR-039 | `runtime_binding.schema.json` | Immutable role-to-transport binding and typed model execution outcome | `contracts/schema` | closed JSON Schema + generated-type drift gate | implemented in `006`; RED/GREEN retained |
| CTR-040 | `richness_report.schema.json` | Snapshot-scoped multidimensional T0/② database richness report | `contracts/schema` | closed JSON Schema + generated-type drift gate | implemented in `006`; RED/GREEN retained |
| CTR-041 | `improvement_proposal.schema.json` | Inert single-owner, evidence-backed improvement proposal | `contracts/schema` | closed JSON Schema + generated-type drift gate | implemented in `006`; RED/GREEN retained |

## Status

The registered schemas and generated bindings are implemented and guarded against drift. PROFILE,
PATH, SCREEN, DELTA, ASK, fact explanation, and provenance-gated retained content use these
generated shapes; the deployment gateway's `/api/v1` prefix is removed before the deliberately
unversioned FastAPI contract. Remaining release tasks collect real-world, capacity, recovery, and
sealed-score evidence; they do not authorize an application to fill a missing contract field.
Any further contract change requires a new recorded red/green unit.
