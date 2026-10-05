# DOM-007 — Query surface

**Status:** Accepted · **The deepest interface in the system** · **ADR:** [architecture](../architecture.md)

Five verbs over one `Entity` / `Fact` / `Evidence` contract. Deep module, simple interface:
the complexity of research, adjudication and bitemporal storage is pulled downward so that
the caller deals with five functions.

Every verb takes an `as_of`. There is no "current" — `now` is a default, not an absence.

---

## `PROFILE(entity_ref, as_of) → Profile`

What we know about one party.

```
Profile
  entity                resolved identity, aliases (with script/language), identity_state
  identifiers           LEI, registry ids, CIK, USCC — each with evidence
  regulatory_status     per jurisdiction: listed | delisted, programme, dates, notes
  connections           grouped by the nine categories, each fact with evidence + validity
  exposure              per topic: { lower, upper, derivation_path, unknown_segments }
  properties            addresses, contact identifiers, founding date, sector
  citations             every evidence item backing the above
  history               fact versions in belief time — what we thought, when
  coverage              which sources were checked, which are overdue, what is unresolved
```

`coverage` is not decoration. An open-world domain cannot prove completeness, so the profile
states explicitly what was and was not looked at. Silence about coverage reads as
completeness, which would be a lie.

---

## `PATH(a, b, as_of, constraints) → Paths`

How two parties connect.

Returns ranked paths, each hop carrying its predicate, direction, validity period and
evidence. Constraints: maximum hops, allowed categories, minimum evidence strength,
`require_all_hops_valid_at(as_of)`.

A path is only as strong as its weakest hop; the response carries the weakest hop's
evidence strength explicitly, so a five-hop chain resting on one blog post cannot be
mistaken for a five-hop chain of registry filings.

---

## `SCREEN(entity_refs[], as_of, topics[]) → ScreenResult[]`

Batch triage. What a compliance user does all day.

Ranked by exposure `upper` (what could be true), displaying the full interval. Each row
carries: resolution confidence (did we even identify this counterparty?), exposure intervals
per requested topic, the single strongest derivation path, and `unresolved` flags.

Rows where the entity could not be resolved are returned as `unresolved`, not dropped. A
screening tool that silently omits what it could not match is dangerous.

---

## `DELTA(from, to, scope) → Change[]`

**The thesis verb.** What changed, why, on what evidence.

```
Change
  change_type       created | retired | qualifier_changed | corroborated | contradicted
                    | entity_merged | entity_split | status_changed | exposure_shifted
  fact_before       nullable
  fact_after        nullable
  cause             new_evidence | re-evaluation | policy_change | correction
  evidence_added    the evidence that caused it
  detected_at       belief time
  effective_at      world time
  policy_version    what interpretation produced this
```

`cause` is what separates this from a diff. *"The source changed"* and *"our interpretation
changed"* look identical in a naive diff and mean opposite things to a user. Distinguishing
them requires `policy_version` and `extractor_version` on every fact version — see
[DOM-003](DOM-003-temporal-model.md).

`MAINTAIN` operations are **not** changes and do not appear here (they appear in coverage).
Counting re-verification as daily increment would inflate the metric carrying thesis T1.

---

## `ASK(question, as_of) → Answer`

Natural language, answered only from what the graph holds.

```
Router
  ├── structural question  ("who ultimately owns X", "how are A and B connected",
  │                         "which directors sit on both boards")
  │      → query planner over the graph → deterministic, exact
  └── narrative question   ("why was this entity sanctioned", "what does the filing say
                            about the joint venture")
         → vector retrieval over EVIDENCE SPANS (not raw documents)
  → fused, answered with mandatory citations
```

**Hard rule:** every answer cites `fact_id`s and `evidence_id`s, and may assert nothing the
graph does not hold. ASK inherits the evidence contract; it is a view over the graph, not a
second opinion about the world.

Evidence spans are the retrieval unit rather than document chunks because spans are already
the atoms the evidence model uses — reusing them keeps one notion of "the supporting text"
instead of two.

Deliberately **not** built: a second entity graph derived from text with generated community
summaries. That would create unsourced text competing with the curated graph. See
[architecture](../architecture.md).

---

**Contract:** [`contracts/schema/query_*.schema.json`](../../contracts/schema/)
**Behaviour:** `BEH-020` … `BEH-029`
