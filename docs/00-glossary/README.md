# Glossary

Every term below is used in exactly **one** sense across this repository. Ambiguity here
propagates into schemas, prompts and metrics, so the glossary is a contract, not a
convenience. If a document uses a term loosely, fix the document.

Terms marked ⚠️ are ones the domain routinely conflates. Those distinctions are the
substance of the system.

---

## Identity

**GLO-001 · Entity**
Something in the world with an identity we track: a Company, a Person, or an Identifier Node.
An entity has one immutable internal id and many external identifiers. An entity is never
"a name" — names are aliases attached to it.

**GLO-002 · Identifier Node** ⚠️
An address, bank account, phone/fax number or registration number modelled as a *node*
rather than an attribute. Two shell companies sharing one registered address is a finding;
it is representable only if the address is a node. Representing these as nodes permits evidence-backed links.

**GLO-003 · Placeholder Entity** ⚠️
An entity we know exists but cannot name — *"Unidentified bank account at Banco Santander,
São Paulo"*. A placeholder is a first-class node with a stable id. It is **not** a null,
**not** a guess, and **not** a merge candidate until evidence names it. Placeholders let us
record structure without fabricating identity.

**GLO-004 · Alias**
A name string for an entity, tagged with script, language, and provenance. `АО Алмалыкский
ГМК`, `Almalyk MMC`, and `JSC Almalyk Mining and Metallurgical Plant` are three aliases of
one entity. An alias is evidence-bearing: we record where we saw it.

**GLO-005 · Transliteration Key**
A deterministic ICU-generated Latin form of an alias, used for *candidate retrieval only*.
It never decides identity.

**GLO-006 · Entity Resolution (ER)**
Deciding whether two mentions denote the same entity. Its output is one of three values:
`merge`, `distinct`, or **`abstain`**. Abstain is a legitimate, recorded outcome — a false
merge contaminates every relationship attached to both entities, so abstaining is cheaper
than guessing.

**GLO-007 · Mention**
A span of text in a document version that refers to an entity, with exact character offsets.
Produced by the NER layer, deterministic, independent of any LLM.

---

## Knowledge

**GLO-010 · Claim** ⚠️
What a *source* asserts. A claim is proposed, not believed. Claims are cheap, plentiful,
and may contradict each other. Anyone may produce claims; only the Adjudicator turns them
into facts.

**GLO-011 · Fact**
What *NodeTrust currently accepts*. A fact is an adjudicated, evidence-backed, versioned
assertion with an explicit period of real-world validity and an explicit period of belief.
Every fact is rebuildable from claims plus evidence plus policy version.

**GLO-012 · Fact Version**
One row in the history of a fact. Superseding a fact closes the current version's belief
period and opens a new one; nothing is overwritten and nothing is deleted.

**GLO-013 · Predicate**
The typed relationship in a claim or fact — `OWNS`, `HOLDS_ROLE_AT`, `CORRESPONDENT_FOR`,
`ACCOUNT_AT`. Predicates carry direction and required qualifiers. `connected_with` is not a
predicate; it is a failure to research.

**GLO-014 · Qualifier**
A predicate-specific attribute a fact must carry to be meaningful: ownership percentage,
role title and scope, interim/permanent, transaction status, currency.

**GLO-015 · Connection Category**
The presentation-level grouping of predicates: *Parents; Ownership,
Control & Organizational Structure; Leadership & Management; Facilitation & Support;
Business Associates; Financial Relationships; Contact Information; Activities; Transactions.*
Categories are a view; predicates are the contract. The mapping is versioned.

**GLO-016 · Relationship vs Transaction** ⚠️
A **transaction** is an *event* — an acquisition, a loan, an asset sale. A **relationship**
is a *state that holds over a period* — parent, subsidiary, lender, correspondent.
"A announced it will acquire B" is a transaction with status `announced`. It does **not**
create the relationship "B is a subsidiary of A"; that relationship normally begins at
closing. Conflating these is the single most common error in this domain.

**GLO-017 · Parent / Child** ⚠️
Deliberately ambiguous in ordinary usage; here it is always qualified.
- **Registered parent** — the parent named in a corporate registry.
- **Accounting-consolidating parent** — GLEIF Level 2's meaning. *Not* beneficial ownership.
- **Ultimate parent** — the top of a chain of consolidating parents.
- **Beneficial owner** — a natural person who ultimately owns or controls.
- **Controlling party** — control by means other than ownership (board, contract, golden share).
These are four different things and are stored as four different predicates. Never relabel
one as another.

---

## Evidence

**GLO-020 · Source**
An origin of information — a registry, a filing system, a publication, a website.
Sources have *per-predicate* authority, not a single global trust score: a registry is
authoritative for legal identity and weak for a transaction rumour.

**GLO-021 · Document Version**
A retrieved artifact, captured and stored at a moment in time, with its bytes preserved.
A page fetched today and the same URL fetched next month are two document versions.

**GLO-022 · Evidence Span**
Exact character offsets into a document version, plus the quoted text, supporting one claim.
A claim with no span is not evidence-backed, whatever else it has.

**GLO-023 · Entailment**
The bounded question: *does this passage support this specific claim?* Asked of an LLM judge
with only the claim and the span in context. This is answerable. *"Is this claim true?"* is
not, and is never asked.

**GLO-024 · Independent Corroboration** ⚠️
Two pieces of evidence are independent only if neither derives from the other. Five outlets
reprinting one press release is **one** independent source, not five. Independence is
assessed, recorded, and used to weight confidence.

**GLO-025 · Citation**
The user-facing rendering of evidence: source, document version, fetch time, publication
time, quoted span, and — where the original was not English — the translation and its
provenance.

---

## Time

**GLO-030 · The four clocks** ⚠️
| Clock | Meaning |
|---|---|
| `published_at` | When the source published this information. |
| `fetched_at` | When we retrieved this document version. |
| `valid_from` / `valid_to` | When the fact holds **in the world**. |
| `recorded_from` / `recorded_to` | When **we believed** this version of the fact. |

An appointment effective 1 July, announced 3 July, discovered by us 5 July, is three
different dates. The UI distinguishes effective time from recorded time. See [DOM-003](../10-domain/DOM-003-temporal-model.md).

**GLO-031 · Bitemporal**
Carrying both real-world validity and belief time, so both *"who was CEO on 2 July?"* and
*"who did we think was CEO on 2 July?"* are answerable.

**GLO-032 · as_of**
Every query takes one. It selects which belief state and which real-world moment to answer
from. There is no "current" without an `as_of`; "now" is a default, not an absence.

**GLO-033 · WorldClock**
The simulation abstraction. Under simulation every source adapter is time-gated and must
refuse any document whose `published_at` is after the simulated date. See
[EVAL-003](../evaluation.md).

**GLO-034 · Change asymmetry** ⚠️
Creating, maintaining and retiring a fact are three different operations with three
different evidence bars. **Retirement requires positive evidence of ending.** A leadership
page that no longer lists someone is not evidence they left.

---

## Risk

**GLO-040 · Exposure**
The degree to which a party is connected to a risk topic through ownership, control or
commercial relationships. **Always computed, never stored** — recomputing it from the graph
at an `as_of` is what makes it explainable.

**GLO-041 · Exposure Interval** ⚠️
Exposure is a range `[lower, upper]`, not a point. `28–100%` means: 28% proven through known
ownership, up to 100% if the unknown segments of the chain turn out adverse. The width of
the interval *is* the honest statement of what we do not know.

**GLO-042 · Risk Topic**
A controlled-vocabulary label for a source of risk, hierarchical, e.g.
`CHINA-FORCED-LABOR` → `CHINA-FORCED-LABOR/XINJIANG-COTTON`. Organized as hierarchical exposure topics.

**GLO-043 · Derivation Path**
The ordered chain of facts and evidence that produced an exposure figure. Every exposure
result returns one. An exposure figure without a derivation path is not shippable.

**GLO-044 · The 50% Rule**
OFAC's aggregation principle: an entity owned 50% or more, in aggregate, directly or
indirectly, by blocked persons is itself blocked. It is *computable* from recorded ownership,
which makes it the backbone of tier T1 evaluation. See [DOM-005](../10-domain/DOM-005-exposure-model.md).

**GLO-045 · Regulatory Status**
Per-jurisdiction listing state (`listed` / `delisted`) with programme, list, and dates.
An entity has one status per jurisdiction, not a single global one.

---

## Machinery

**GLO-050 · Role**
One of seven typed contracts: Planner, Researcher, Extractor, Resolver, Adjudicator,
Maintainer, Judge. A role is a contract, not a process.

**GLO-051 · Producer / Committer** ⚠️
The two *deployable agents* and the trust boundary between them.
**Producer** = Planner + Researcher + Extractor, separated into capability-specific processes. The
Planner alone has an RLS-scoped read-only database role and never sees fetched content; Researcher
and Extractor have no database handle. **Committer** = Resolver + Adjudicator + Maintainer; it writes
only through commit functions and may reach allowlisted model endpoints, never sources or arbitrary
third-party content.

**GLO-052 · Blackboard**
The durable typed-artifact coordination pattern. Producer roles exchange content-addressed
`ResearchTask`, `EvidencePack`, and ClaimSet artifacts through the filesystem mailbox in
[ARC-010](../architecture.md). After ClaimSet verification,
PostgreSQL is the authoritative ledger for claims, decisions, facts, operational state, and outbox.
Roles do not call one another.

**GLO-053 · ClaimSet**
The signed artifact the Producer hands to the Committer. The only channel across the trust
boundary in that direction, and the unit that makes commit replayable without re-running research.
Its detached bounded envelope signs the digest of an RFC 8785 canonical payload with Ed25519; see
[architecture](../architecture.md).

**GLO-054 · Port / Adapter**
A port is an interface owned by this system; an adapter is an implementation of it.
Four ports: Source, Research, Orchestrator, Model. Adapters are swappable and measurable.

**GLO-055 · Harness** ⚠️
An agentic CLI runtime (Claude Code, Codex, open-source equivalents). A harness appears in
**two** unrelated roles here — as a *research adapter* at runtime, and as a *software factory*
building this repository — and is measured separately in each. Never mix the two numbers.

**GLO-056 · Watch Target**
A source URL or API endpoint tracked for a specific entity and predicate, carrying a yield
score. Low-yield targets are demoted, never deleted, so they can revive.

**GLO-057 · Review Case**
A future-compatible ambiguity record. In the MVP it is **not** a queue routed to a human: the
Adjudicator deterministically records `reject`, `abstain`, or `follow_up`, with reasons, coverage,
and any bounded next ResearchTask. A human workflow requires an explicit reviewed change.

**GLO-058 · Run / Config Hash**
A run is one execution of a pipeline for one simulated day. Its config hash is the content
address of every axis that could affect the result: adapters, models, prompts, dataset/source
snapshot, code commit, seed. Every execution has a unique RunEnvelope; equal deterministic inputs
and recordings must produce the same canonical semantic digest. See
[EVAL-012](../evaluation.md).

---

## Storage

**GLO-060 · System of Record**
PostgreSQL. Holds identity, evidence, claims, decisions, fact versions, operational state and
the outbox. If it is not in Postgres, it is not authoritative.

**GLO-061 · Projection**
Neo4j. Derived, idempotent, and **rebuildable from Postgres alone**. If a projection change
cannot be reproduced by replaying the outbox, it is a defect.

**GLO-062 · Outbox**
The transactional queue of committed changes awaiting projection. Written in the same
transaction as the fact it describes, which is what makes the two stores agree.

**GLO-063 · Operational Memory**
Structured, schema-backed state the crew carries between days: watch targets, yield scores,
open questions, unresolved cases, source failure counts, freshness state. Deliberately
**not** prose — prose memory drifts and becomes a competing source of truth.
