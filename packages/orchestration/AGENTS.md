# orchestration

The Orchestrator port. How the seven roles are driven — swappable, so orchestration style becomes a measurable question.

## Owns
- The Orchestrator port and DayPlan / DayResult contracts
- Capability-separated scheduling, operational run history, and bounded research strategies
- The scheduler, in both concurrent and deterministic modes
- The typed content-addressed Producer mailbox, atomic actor leases, and semaphores
- ClaimSet canonicalization/signing helpers and exact network-denied recording lookup

## Does not own
- Owning domain logic. Orchestration sequences roles; it does not decide anything.
- Introducing nondeterminism into the deterministic mode.
- Giving Researcher or Extractor a PostgreSQL handle. Committer transaction advisory locks belong
  to storage; Producer actor ownership uses mailbox leases.
- Falling back to a live source/model call when replay misses a recording.
