# DOM-002 — Relation taxonomy

**Status:** Accepted · **ADR:** [architecture](../architecture.md)

## Two levels, deliberately

**Categories** are presentation. **Predicates** are the contract.

Nine presentation categories group explicit predicates. Each predicate defines its direction, qualifiers, and temporal fields.

The category ↔ predicate mapping is **versioned** (`taxonomy_version`), so a future switch to
FollowTheMoney or a bespoke taxonomy is a mapping change, not a schema migration.

## The nine categories

| Category | Contains |
|---|---|
| Parents | Registered, consolidating and ultimate parent relations |
| Ownership, Control & Organizational Structure | Shareholding, control without ownership, branches, divisions |
| Leadership & Management | Directorships, officer roles, senior management |
| Facilitation & Support | Facilitators, enablers, agents acting for a party |
| Business Associates | Partners, JV counterparties, close associates |
| Financial Relationships | Accounts, correspondents, creditors, lenders |
| Contact Information | Shared address, phone, fax, email domain |
| Activities | Sector, product, end-use |
| Transactions | Acquisitions, investments, asset sales, financings |

## Predicate requirements

Every predicate declares:

```
predicate_id            OWNS
category                Ownership, Control & Organizational Structure
subject_types           [Company, Person]
object_types            [Company]
direction               subject → object, not symmetric
required_qualifiers     [percentage | percentage_unknown_reason]
optional_qualifiers     [instrument, voting_rights]
temporal                required: valid_from; valid_to nullable
authority_ranking       registry > filing > company_disclosure > news > aggregator
creation_bar            corroborated | single_authoritative
retirement_bar          positive_evidence_only
```

`authority_ranking` is **per predicate**. A national registry is authoritative for `OWNS`
and weak for `ACQUIRED`; a press release is the opposite. A single global "trust score" per
domain would be wrong for both.

## Banned predicates

`connected_with`, `linked_to`, `associated_with`, `partnered_with`, `related_to`.

These are not relationships; they are the absence of research. If the evidence supports only
a vague association, the correct output is a `ReviewCase`, not a vague edge.

## Transaction status is not relationship existence

Transactions carry `status ∈ {rumored, announced, signed, approved, completed, terminated}`.

**A transaction with status `announced` creates no ownership relationship.** The relationship
begins at `completed`, with `valid_from` = closing date. A pipeline that promotes announced
transactions to ownership edges will be caught by `INV-014` and by the T0 invariant checks.

Nor does a new CEO announcement automatically close the incumbent's role: scope may differ,
and co-CEOs exist. See [DOM-003](DOM-003-temporal-model.md).

**Contract:** [`contracts/schema/predicate.schema.json`](../../contracts/schema/predicate.schema.json),
[`contracts/schema/fact.schema.json`](../../contracts/schema/fact.schema.json)
**Invariants:** `INV-010` … `INV-016`
