# graph-projection

Idempotent projection of committed facts from the Postgres outbox into Neo4j.

## Owns
- Outbox consumer, ordered, resumable, idempotent
- Cypher writes for entities, relationships, evidence links
- Full rebuild from event 0
- projection_status bookkeeping

## Does not own
- Writing anything to Neo4j that is not derivable from Postgres.
- Reading from Neo4j to make a decision. Neo4j is a view.
