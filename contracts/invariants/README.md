# Invariants

One file per `INV-*`. Every invariant states **where it is enforced**, and the strongest
available level is required.

| Level | Violable? |
|---|---|
| `database` | No — the state is unrepresentable |
| `runtime` | Yes, if the code is wrong |
| `property` | Yes, in production |

## Register

| ID | Invariant | Enforced at | Owner |
|---|---|---|---|
| INV-001 | Every entity has a non-null `identity_state` | database | storage |
| INV-002 | Every entity attribute that is not self-evident carries an evidence id | runtime | storage |
| INV-003 | A placeholder is never merged without evidence naming it | runtime + property | resolution |
| INV-010 | Every fact's predicate exists in the predicate registry | database (FK) | storage |
| INV-011 | Banned vague predicates cannot be written | database (FK, absent from registry) | storage |
| INV-012 | Subject and object types match the predicate's declared types | runtime | domain |
| INV-013 | Required qualifiers for a predicate are present | runtime | domain |
| INV-014 | A transaction with `status != completed` creates no ownership relationship | runtime + property | adjudication |
| INV-015 | Aggregate ownership of one entity over one interval does not exceed 100% without an explanation | property (T0) | evals |
| INV-016 | `A acquired B` and `B acquired A` cannot both hold for one event | property (T0) | evals |
| INV-020 | Retirement requires positive evidence; an absence observation never retires a fact | database (CHECK) + runtime | storage, adjudication |
| INV-021 | Belief periods for one `fact_id` never overlap | **database (EXCLUDE)** | storage |
| INV-022 | `valid_to >= valid_from`; `recorded_to >= recorded_from` | database (CHECK) | storage |
| INV-023 | A closing date is never before its announcement date | property (T0) | evals |
| INV-024 | `fetched_at` is never used as `valid_from` | runtime + property | extraction |
| INV-025 | MAINTAIN produces no new fact version | runtime + property | adjudication |
| INV-030 | Judge **provider** != extractor provider for the same claim | runtime (model port + commit fn) | models, storage |
| INV-031 | Confidence weights independent groups, not raw citation count | runtime + property | adjudication |
| INV-032 | An accepted fact has ≥1 evidence span with verdict `entailed` | database (commit fn) | storage |
| INV-033 | Evidence presence rate is exactly 1.0 | property (T0) | evals |
| INV-034 | A quoted span matches the document version at its offsets | property | evals |
| INV-035 | Translated evidence retains the original text | database (CHECK) | storage |
| INV-040 | Exposure `lower <= upper`, always | property | domain |
| INV-041 | Postgres and Neo4j 50%-rule closures agree | property (T1) | evals |
| INV-042 | Adding ownership evidence never lowers the exposure lower bound | property | domain |
| INV-043 | Every exposure result carries a non-empty derivation path | runtime (schema) | domain |
| INV-044 | `indeterminate` is returned when `lower < 50 <= upper` | property | domain |
| INV-050 | Two people are never merged on name alone | runtime + property | resolution |
| INV-051 | A domain or website is never an identity key | runtime | resolution |
| INV-052 | Registry id is `(namespace, value, jurisdiction)` | database (UNIQUE) | storage |
| INV-053 | Embeddings retrieve candidates; they never decide | runtime | resolution |
| INV-054 | Abstain is recorded, not silently dropped | database (NOT NULL outcome) | storage |
| INV-055 | A merge is reversible: both prior identities retained | runtime + property | resolution |
| INV-060 | The **research worker** holds no database credential (the Planner's read-only role is separate) | deployment + **fitness test** | worker |
| INV-061 | The committer resolves **no host outside the model allowlist** | deployment + **fitness test** | worker |
| INV-062 | A research adapter cannot hold a DB handle | runtime (conformance suite) + fitness test | research |
| INV-063 | Roles never call each other; only the ledger connects them | **fitness test** (import-linter) | orchestration |
| INV-064 | The ClaimSet signature verifies before commit | runtime | adjudication |
| INV-065 | The Planner process never receives fetched content | deployment + property | worker |
| INV-066 | No document enters except through the Source port (**one door**) | fitness test + property | sources |
| INV-067 | `domain` imports nothing internal; layer import contracts hold | **fitness test** (import-linter) | all |
| INV-068 | No DB role holds table DML on `fact_versions`, `entities`, `claims` | **fitness test** (pg_catalog) | storage |
| INV-070 | Reprojecting Neo4j from event 0 equals incremental projection | property | graph-projection |
| INV-080 | Equal deterministic inputs/config/WorldClock/source snapshot/recordings produce an identical canonical semantic digest; run envelopes remain unique | property (CI), **T0 / ②** | simulation |
| INV-081 | Trace content never becomes a fact without the evidence path | runtime + property | observability |
| INV-090 | The scorer never emits a label into logs, traces or errors | review + property | *(sealed repo)* |
| INV-091 | No denied MCP server is registered for the Producer | **fitness test** (tool registry) | sources |
| INV-092 | Every registered MCP tool's description hash matches the committed manifest | **fitness test** (CI) | sources |
| INV-093 | A runtime MCP result without a `published_at` is rejected in replay mode | runtime (Source port) | sources |
| INV-100 | A correctness metric is never computed over `production`-seeded inverse-path cases | runtime + property | evals |
| INV-101 | An uncalibrated strategy-rubric score is never reported | runtime | evals |
| INV-102 | Required evidence is deleted only after every dependent accepted fact is re-adjudicated and none remains accepted without retained support | database (`ON DELETE RESTRICT` + `SECURITY DEFINER`) + property | storage |
| INV-103 | A run reaches `completed` only after its CTR-026 checkpoint is verified and atomically published in the accepted failure domain | database state transition + runtime/fault property | storage |
| INV-104 | Replay performs no live source/model call; an exact recording miss produces an explicit incomplete outcome | deployment network denial + runtime + fitness test | simulation |
| INV-105 | No entity label is returned or rendered unless it resolves to an alias row carrying a non-null `evidence_id` | **database** (`entity_aliases.evidence_id NOT NULL` + FK to `evidence_spans`) | storage |
| INV-106 | Every rendered relationship label resolves to a registered CTR-003 predicate; no client composes a label from a predicate id | **API** (registry join) + fitness test over `apps/web/src` | storage, api, web |
| INV-107 | No two person entities are merged on name alone; a merge requires a shared authoritative identifier | **database** (merge path requires a matching identifier row) | resolution, storage |
| INV-108 | No fact is committed without a `DecisionEvent` recording the bar it cleared | **database** (`commit_claimset` requires a decision per accepted fact) | storage, worker |
| INV-109 | The Researcher and Extractor hold no database handle at any point in a run | **fitness test** over the composed pipeline's Producer objects | worker, orchestration |
| INV-110 | A subscription CLI model transport has no repository/database/tool capability and never falls back | deployment sandbox + runtime + fitness test | models |
| INV-111 | Every model-derived accepted claim is independently adjudicated before its storage commit | runtime composition + database commit invariant | worker |
| INV-112 | A richness/evaluation report contains no composite score and every metric carries dataset, config, tier and quadrant | closed schema + runtime | evals |
| INV-113 | A company-brain proposal cannot contain or apply code, evaluator, gold-label or promotion mutations | closed schema + runtime + before/after digest | maintainer |

## Note

The strongest invariants in this register — INV-021, INV-032, INV-060, INV-061 — are
structural. They are not tested so much as *made impossible*. That is the intent: the property
tests for them exist to catch a regression in the structure, not to be the primary defence.

## Fitness tests

Invariants marked **fitness test** are enforced by
[architecture](../../docs/architecture.md): import-linter contracts, process
capability tests, `pg_catalog` privilege assertions and tool-registry checks, all running in
CI and blocking the merge gate.

They exist because of a question worth repeating: *what mechanically fails if someone violates
this?* An invariant with no answer to that is a sentence, not an invariant.
