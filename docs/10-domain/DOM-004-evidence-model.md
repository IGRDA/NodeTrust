# DOM-004 — Evidence model

**Status:** Accepted · **Carries thesis T2** · **ADR:** [architecture](../architecture.md)

## The rule

**No accepted fact without an evidence span that an entailment judge confirms.**

There is no debug mode, no bootstrap mode, and no "we'll add citations later" mode. A code
path that can create a fact without evidence is a defect regardless of what it is for.

## The chain

```
Source                    an origin: a registry, a filing system, a publication
  └─ DocumentVersion      retrieved bytes, preserved, with fetched_at + published_at
       └─ EvidenceSpan    exact char offsets + quoted text
            └─ Claim      what this span asserts, typed
                 └─ Fact  what we accept, after adjudication
```

Every link is stored. A fact can always be walked back to the bytes it came from, and those
bytes can be re-judged when the judge improves.

## Entailment is a bounded question

The judge is asked exactly one thing, with exactly two things in context:

> Given this passage, and only this passage, is this specific claim supported?
> Answer: `entailed` / `not_entailed` / `partially_entailed` (with which qualifiers fail).

It is **never** asked *"is this true?"* That question is unbounded, invites the judge's own
priors, and inherits precisely the hallucinations we are trying to detect.

**Hard constraint:** the judge's **provider** must differ from the extractor's provider for
the same claim — not merely the model id. Same-family judging inflates scores through
self-preference bias, and since entailment feeds the primary metric, that bias would corrupt
every number in the project. Enforced in the model port as a hard failure, `INV-030`
([architecture](../architecture.md)).

*Known gap, accepted:* a single judge gives no ambiguity signal — a confidently wrong verdict
looks like a confidently right one. The two-judge panel alternative is recorded in ADR-0038
with its re-open trigger.

## Independent corroboration

Two evidence items are independent only if neither derives from the other.

Five news outlets reprinting one press release is **one** independent source. So is a
registry record and an aggregator's copy of that registry record. Independence is assessed
by:

1. **Derivation detection** — shared verbatim spans, explicit attribution ("according to
   Reuters"), syndication markers, identical publication timestamps.
2. **Source-family grouping** — outlets under one owner, mirrors of one registry.
3. **Recorded, not inferred at query time** — `evidence_independence_group` is stored, so
   confidence is reproducible.

Confidence weights independent groups, not raw citation count. `INV-031`.

## Per-predicate authority

There is no single trust score per domain. Authority is a function of *(source, predicate)*:

| Predicate | Strongest evidence |
|---|---|
| `OWNS` | National registry, regulatory filing |
| `HOLDS_ROLE_AT` | Company's own announcement, registry officer record |
| `ACQUIRED` (status=completed) | Regulatory filing, exchange notice, closing announcement |
| `SANCTIONED_BY` | The sanctioning authority's own list |
| `ACCOUNT_AT` | Court filing, regulatory action, the institution's own record |

A source ranked low for one predicate may be authoritative for another. Rankings live on the
predicate definition ([DOM-002](DOM-002-relation-taxonomy.md)), not on the source.

## Translation is provenance

Non-English evidence carries both forms:

```
evidence_span
  original_text          "Камаз внёс 160 210 540 руб. в уставный капитал"
  original_language      ru
  original_script        Cyrl
  translated_text        "Kamaz contributed RUB 160,210,540 to the authorized capital"
  translation_provenance { translator: <model|service>, version, at }
```

The entailment judge can be run against either form, which is itself a metamorphic test: a
claim entailed by the original but not the translation indicates a translation defect, not
a research defect. Translation provenance must remain visible.

## What is stored, always

Source URL · document version id · `fetched_at` · `published_at` (or explicit null) ·
exact span offsets · quoted text · retrieval method · extractor version · prompt version ·
policy version. The last three are what let us distinguish *the source changed* from
*we changed*.

**Contract:** [`contracts/schema/evidence.schema.json`](../../contracts/schema/evidence.schema.json),
[`contracts/schema/claim.schema.json`](../../contracts/schema/claim.schema.json)
**Behaviour:** `BEH-006`, `BEH-007`
**Invariants:** `INV-030` … `INV-035`
