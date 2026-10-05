# maintainer

Freshness, watch targets and scheduling. Decides what the next day looks at.

## Owns
- Per-predicate freshness SLAs and overdue computation
- Watch targets with yield scores; demotion, revival, promotion of discoveries
- Source failure counting
- Operational memory tables (structured, never prose)
- Next-check scheduling and coverage reporting

## Does not own
- Accepting facts.
- Storing free-text notes. Operational memory is schema-backed.
