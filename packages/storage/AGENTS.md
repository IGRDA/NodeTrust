# storage

PostgreSQL system of record: migrations, repositories, and the SECURITY DEFINER commit functions that are the only write path to facts.

## Owns
- Schema migrations, constraints, exclusion constraints, RLS policies
- RLS-scoped read-only role for the Planner; no role at all for Researcher, Extractor, or signer
- Committer, projector, judge, and read-only API roles
- Commit functions, including prepare_knowledge_change and decide_knowledge_change for operator authorization
- Repositories (read side) for every table group
- Outbox writes, in the same transaction as the fact

## Does not own
- Deciding whether a claim should be accepted. That is adjudication.
- Exposing table-level INSERT/UPDATE on facts to any role, ever, including in tests.
- Adding a generic Producer database role or letting operator authorization override adjudication.

The Committer may record deterministic accept/reject/abstain/follow-up events. Follow-up tasks are
visible to the Planner only through its RLS-scoped planning view. Evidence remains protected by
`ON DELETE RESTRICT`; the only eventual exception is CON-008's separately tested
`SECURITY DEFINER` deletion workflow.
