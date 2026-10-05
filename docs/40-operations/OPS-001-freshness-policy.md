# OPS-001 — Freshness policy

**Status:** Accepted · **ADR:** [architecture](../architecture.md)

The Maintainer's policy decides what tomorrow looks at. Three mechanisms.

## 1. Per-predicate freshness SLAs

Different facts go stale at different rates. One global re-check interval would be wasteful
for ownership and negligent for sanctions status.

| Predicate family | Target | Rationale |
|---|---|---|
| `SANCTIONED_BY` / regulatory status | 1 day | Changes without warning; the highest-consequence field |
| `HOLDS_ROLE_AT` (leadership) | 7 days | Announced, then reported; a week is generous |
| `OWNS` / control | 30 days | Registry-driven, slow-moving |
| Transactions in flight (`announced`, `signed`, `approved`) | 3 days | Status transitions are the point |
| `ACCOUNT_AT`, `CORRESPONDENT_FOR` | 90 days | Rarely re-disclosed |
| Contact information | 90 days | Low volatility, high shared-identifier value |

`freshness_state` tracks `last_verified_at` per `(entity, predicate)`. What is overdue drives
the day's plan. A verification that finds no change updates `last_verified_at` and creates
**no** fact version — that is a MAINTAIN, not a change.

## 2. Watch targets with yield scores

```
watch_target
  entity_id, predicate_scope, url_or_endpoint, source_id
  yield_score            decayed count of useful evidence produced
  consecutive_empty      how many checks produced nothing
  consecutive_failures   how many checks errored
  status                 active | demoted | quarantined
  next_check_at
```

- A target that yields nothing `N` times is **demoted**, never deleted — its score decays but
  it can revive. Deleting loses the knowledge that we ever looked.
- A target failing repeatedly is **quarantined** with backoff. Quarantine is not evidence of
  anything about the entity.
- The Researcher may **always explore off-list**. Watch targets are a prior, not a cage.
- A discovery that yields evidence is **promoted** onto the list automatically, with its
  provenance.

This is the mechanism your notes describe: maintain URL lists, allow freedom beyond them,
demote what goes stale.

## 3. Asymmetric evidence bars

The rule from [DOM-003](../10-domain/DOM-003-temporal-model.md), operationalised:

| Operation | Bar | Effect |
|---|---|---|
| **CREATE** | Predicate's `creation_bar` — corroborated, or single authoritative primary | New fact version |
| **MAINTAIN** | One successful re-verification | Updates `last_verified_at` only |
| **RETIRE** | **Positive evidence of ending** | Closes validity; new fact version |

**An observation of absence never retires a fact.** A leadership page that no longer lists
someone, a registry record without the shareholder, a 404 — each creates an
`absence_observation`, raises a `ReviewCase`, and may trigger targeted research. It does not
change the graph. `INV-020`.

## Research questions must be specific

The Planner turns overdue state into bounded questions:

> ✅ "The group CEO role for `<entity>` has not been verified within its 7-day target. Check
> the official leadership page and any announcements since 2026-03-01."
>
> ✅ "An article reports an acquisition of `<entity>`. Determine whether the transaction is
> announced, approved, completed or cancelled."
>
> ✅ "Two records may denote the same legal entity. Find an authoritative identifier that
> confirms or rejects the match."
>
> ❌ "Research `<entity>` completely."

The last one is unbounded, unbudgetable and unmeasurable.
