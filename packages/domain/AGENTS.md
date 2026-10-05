# domain

Pure domain types, predicates, invariants and the functions that operate on them. The deepest module in the system: everything imports it, it imports nothing from this repo.

## Owns
- Entity, Fact, Claim, Evidence, Exposure types (generated from schema, re-exported)
- Predicate definitions, qualifiers, authority rankings, category mapping
- Bitemporal algebra: overlap, supersede, as_of selection
- Exposure interval arithmetic and the 50%-rule closure (reference implementation)
- Invariant predicates as pure functions

## Does not own
- Any I/O whatsoever. No database, no network, no filesystem, no clock.
- Any LLM call.
- Anything that cannot be tested with pure inputs.
