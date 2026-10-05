# DOM-003 — Temporal model

**Status:** Accepted · **Carries thesis T1** · **ADR:** [architecture](../architecture.md)

## The four clocks

| Clock | Meaning | Source |
|---|---|---|
| `published_at` | When the source published this | The document. Often absent — then it is `null`, never inferred. |
| `fetched_at` | When we retrieved this document version | Our fetcher. Always known. |
| `valid_from` / `valid_to` | When the fact holds in the world | Extracted from evidence. |
| `recorded_from` / `recorded_to` | When we believed this version | Our commit transaction. Always known. |

An appointment effective **1 July**, announced **3 July**, discovered by us **5 July** is
three dates. Storing one of them and calling it "the date" destroys the ability to answer
either of the two questions this system exists to answer.


## The two questions

Bitemporality exists to answer both of these, and no single-clock model can:

- **"Who was CEO on 2 July?"** → filter on `valid_from`/`valid_to`.
- **"Who did we believe was CEO on 2 July?"** → filter on `recorded_from`/`recorded_to`.

The second is what makes a correction auditable. When we learn on 20 July that our 5 July
belief was wrong, we do not overwrite: we close the belief period and open a new one. The
old belief remains queryable forever, which is what a compliance user needs when asked
*"what did you know, and when?"*

## Unknown dates stay unknown

`fetched_at` is never a proxy for `valid_from`. A crawl date is evidence about our crawler,
not about the world. Where a date is genuinely unknown, the field is `null` and carries a
`date_unknown_reason`. A fact with an invented `valid_from` is worse than a fact with none,
because it silently poisons every temporal query and every T1 computation.

## Change asymmetry — GLO-034

Three operations, three evidence bars. This is the single most important behavioural rule
in the system, and it comes directly from the observation that a *new* connection and a
*maintained* connection are not the same event.

| Operation | Meaning | Evidence bar |
|---|---|---|
| **CREATE** | This relationship did not exist in our graph; now it does | Highest. Corroborated, or a single authoritative primary source, per the predicate's `creation_bar`. |
| **MAINTAIN** | We already believed this; a source re-confirms it | Lowest. One successful re-verification refreshes `last_verified_at`. Creates **no** new fact version. |
| **RETIRE** | This relationship has ended | **Positive evidence only.** A removal, a resignation notice, a delisting, a completed divestiture. |

**Absence is never evidence of ending.** A leadership page that no longer lists someone, a
registry record that no longer shows a shareholder, a source that 404s — none of these
retire a fact. They create an *observation of absence*, which raises a `ReviewCase` and may
trigger targeted research. Enforced by `INV-020`.

This asymmetry is also why the delta metric is meaningful: most days, most of the graph is
maintained. Counting maintenance as "daily increment" would inflate the number that carries
thesis T1.

## Fact versioning

```
fact_versions
  fact_id            stable across versions
  version_no
  subject / predicate / object / qualifiers
  valid_from, valid_to          -- world time
  recorded_from, recorded_to    -- belief time, recorded_to NULL = current belief
  status                        accepted | retired | superseded
  evidence_ids[]
  policy_version, extractor_version, taxonomy_version
```

Two versions of the same fact may never have overlapping belief periods. This is enforced by
a **Postgres exclusion constraint**, not by application code — the bad state is
unrepresentable rather than merely tested for. See [OPS-003](../40-operations/OPS-003-permissions.md)
and `INV-021`.

`policy_version` and `extractor_version` are stored per version so that
*"the source changed"* can be distinguished from *"our interpretation changed"*. Without
them, a delta metric cannot tell improvement from churn.

**Contract:** [`contracts/schema/fact.schema.json`](../../contracts/schema/fact.schema.json)
**Behaviour:** `BEH-003`, `BEH-004`, `BEH-005`
**Invariants:** `INV-020` … `INV-025`
