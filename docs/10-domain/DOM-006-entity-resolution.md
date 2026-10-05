# DOM-006 — Entity resolution

**Status:** Accepted · **Highest-risk subsystem** · **ADR:** [architecture](../architecture.md)

## Why this gets the most quality effort

A false merge contaminates every relationship attached to both entities, silently, and the
contamination survives every later correction to the sources. A missed merge costs recall.
A false merge costs *correctness of things that were previously right*. The two errors are
not symmetric, and the policy reflects that.

## Three outcomes, not two

```
merge     — same entity, with recorded evidence for the decision
distinct  — different entities, with recorded evidence
abstain   — insufficient evidence to decide
```

**Abstain is a success state.** It preserves ambiguity rather than resolving it wrongly, and
it produces a `ReviewCase`. A resolver with a low abstain rate is not a good resolver; it is
an overconfident one.

## The sequence

```
1. Strong identifier match        LEI, registry number + jurisdiction, CIK, USCC
                                  → deterministic, high precision, no model involved
2. Candidate generation           transliteration keys, fuzzy name, multilingual
                                  embeddings, shared identifier nodes
                                  → recall-oriented, cheap, never decides
3. Contextual comparison          jurisdiction, incorporation date, address, officers,
                                  sector, temporal plausibility
4. Decision                       merge | distinct | abstain, with evidence
```

Steps 2 and 4 must stay separate. Embeddings and fuzzy matching **retrieve candidates**;
they never make the final call. Conflating them is how similar names become one entity.

## Multilingual from day one

This domain is not Latin-script. The entities that matter carry Cyrillic, Chinese and Arabic
names, and their authoritative registries publish in those scripts.

```
alias
  text            "АО Алмалыкский Горно-Металлургический Комбинат"
  script          Cyrl
  language        ru
  translit_key    "AO Almalykskiy Gorno-Metallurgicheskiy Kombinat"   (ICU, deterministic)
  alias_type      legal_name | trade_name | former_name | abbreviation | transliteration
  evidence_id     where we saw it
```

Transliteration is **deterministic** (ICU rules, versioned) so match keys are reproducible
across runs — a prerequisite for metamorphic stability. Multilingual embeddings retrieve;
they do not decide.

## Known traps, encoded as rules

| Trap | Rule |
|---|---|
| Shared website | A holding company and five subsidiaries may share one domain. Domain is evidence, **never** an identity key. |
| Name match on people | Never merge two people on name alone. Requires role, organisation, timeline or a source-specific identifier. |
| Brand vs legal entity | `BRAND_OF` is a predicate. It is not an alias. |
| Former names | A former name is an alias with a validity period, not a distinct entity — and not a current name. |
| Registry number reuse | Some jurisdictions reuse numbers. Registry id is `(namespace, number, jurisdiction)`, never the bare number. |
| Placeholder promotion | Promoting a placeholder to a named entity is a *merge decision* with the same three outcomes and the same evidence bar. |

## Candidate tooling

Splink is a candidate for probabilistic record linkage once structured datasets are large
enough to train on. It is a *candidate generator and scorer*, evaluated as an adapter behind
the same interface — never an oracle. Deferred to M4.

## Evaluated separately

ER errors must never hide inside overall graph accuracy. Its own metrics:

- **Alias invariance** — proportion of alias queries resolving to the same node.
- **Collision resistance** — proportion of similar-name distinct entities kept distinct.
- **Abstain calibration** — of abstained cases, how many were genuinely ambiguous.
- **False-merge rate** — weighted heavily; a single false merge outweighs many misses.

Alias and collision test cases are generated automatically from entities the system has
already discovered, so this suite grows for free. See [EVAL-002](../evaluation.md).

**Contract:** [`contracts/schema/resolution_decision.schema.json`](../../contracts/schema/resolution_decision.schema.json)
**Behaviour:** `BEH-013` … `BEH-016`
**Invariants:** `INV-050` … `INV-055`
