# DOM-001 — Ontology

**Status:** Accepted · **Decides:** what node types exist · **ADR:** [architecture](../architecture.md)

## Principle

Start small, but start with the *right shape*. Every node type added later that changes how
identity works is a migration; every node type added later that is just another label is
cheap. So the MVP includes the types that change the shape of entity resolution, and excludes
the ones that only add coverage.

## Node types

| Type | In MVP | Why |
|---|---|---|
| `Company` | ✅ | The subject of the domain. |
| `Person` | ✅ | Directors, officers, owners, sanctioned individuals. |
| `Address` | ✅ | Shared-address links are a primary discovery mechanism. |
| `BankAccount` | ✅ | Where sanctions-evasion evidence actually lives. Often partially masked (`XXXXXXXX9068`). |
| `PhoneNumber` | ✅ | Cheap, high-signal shared identifier. |
| `RegistrationId` | ✅ | LEI, CIK, company number, Unified Social Credit Code. Modelled as a node so one id can be contested by two entities. |
| `RiskTopic` | ✅ | Controlled vocabulary; target of exposure. |
| `Jurisdiction` | ✅ | Small, closed set; carries regulatory status. |
| `DocumentVersion` | ✅ | Evidence is part of the graph, not beside it. |
| `Vessel` | ❌ M6+ | Needs IMO/AIS sources, largely paid. |
| `Security` | ❌ M6+ | Needs ISIN feeds, largely paid. |
| `Aircraft` | ❌ M6+ | Same. |

## The three identity states

Every `Company` and `Person` node is in exactly one of three states. This is a required
field, not an inference.

```
resolved     — we have a stable identity backed by a strong identifier
               (LEI, registry number, CIK) or by adjudicated evidence.

candidate    — we believe this is an entity, we have a name, we do not yet have
               a strong identifier. May merge into a resolved entity later.

placeholder  — we know a party exists in a structure but cannot name it.
               "Unidentified bank account at Banco Santander, São Paulo."
               Has a stable id. Participates in relationships. Never merged
               until evidence names it.
```

**Why placeholders are first-class.** Without them, a system that discovers *"funds moved
from an account at Banco de Fomento to an account at Banco Santander"* must either invent an
account identity or discard the structure. Both are wrong. The placeholder records exactly
what is known — a party exists at this position in this structure — and nothing more. It is
the ontological form of "I don't know", and it is what lets the graph stay honest.

Consequence: entity resolution must handle placeholder→candidate→resolved promotion as a
tracked, evidenced, reversible transition. See [DOM-006](DOM-006-entity-resolution.md).

## What is not a node

- **A brand is not a company.** `Example Brand` (brand) and `Example Holdings Ltd` (legal entity) are
  related, not identical. Brand is a predicate, not an alias.
- **A corporate group is not a company.** Group-level statements attach to a `CompanyGroup`
  when one is evidenced, never silently to the parent.
- **A name is not an entity.** Names are aliases, tagged with script, language and source.

## Attributes vs nodes

An attribute belongs on the node when it cannot be shared and is not evidence-bearing
(founding date, entity type). It becomes a node when two entities could share it — because
sharing is the signal.

## Required fields on every entity

`internal_id` · `type` · `identity_state` · `created_from` (bitemporal) · `evidence_ids`
for anything that is not self-evident. There is no entity without provenance.

**Contract:** [`contracts/schema/entity.schema.json`](../../contracts/schema/entity.schema.json)
**Invariants:** `INV-001`, `INV-002`, `INV-003`
