# CON-004 — Personal data

**Status:** Binding · **Enforced at:** Schema + review

## Rule
Person nodes hold **professional and public-record information only**: roles, directorships,
official biographies, sanctions designations, business addresses, registry-recorded details.

## Never collected
Home addresses · personal contact details · family relationships not part of a public
ownership or control record · health, religion, political affiliation or any special-category
data · anything inferred about a private individual rather than evidenced about a public role.

## Design consequences
- Every person-related field states its lawful basis and its public-record source.
- Every person fact carries evidence, so the origin of every attribute is inspectable —
  which is also what makes a rectification request answerable.
- Retention follows the source: if a record is withdrawn, its documents remain as evidence of
  what was published, and the belief-time model records that we no longer hold the fact.
- Person nodes appear in the graph because ownership and control run through people. Names
  are not merged on similarity ([DOM-006](../10-domain/DOM-006-entity-resolution.md)) —
  a false merge here is a false accusation.
