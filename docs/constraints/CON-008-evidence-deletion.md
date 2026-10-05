# CON-008 — Governed evidence deletion

**Spec:** CON-008 · **Status:** Binding · **Owner:** `packages/storage` ·
**Enforced at:** source admission + `ON DELETE RESTRICT` + `SECURITY DEFINER` deletion function +
integration/property tests · **ADR:** [architecture](../architecture.md)

**Depends on:** CON-003, DOM-003, DOM-004, DB-003, CTR-027 · **Invariant:** INV-102

**Rationale:** a binding erasure duty must be satisfied without leaving an accepted fact unsupported
or silently erasing the history of NodeTrust's decisions.

## Rule

Evidence, source documents, claims, decisions and fact history are retained for the project lifetime
by default. Earlier physical deletion requires a binding legal or licence authority represented by
a validated deletion request. Preference, storage pressure, source failure, age, or absence from a
later page is not deletion authority.

No content may be deleted until the privileged workflow has frozen the target, computed its complete
dependency closure across live stores, caches, recordings and recovery copies, re-adjudicated every
dependent accepted fact, created any replacement-supported fact version, closed every unsupported
current belief, and proven that no accepted fact retains the target as required evidence.

## Required state machine

```text
requested → authority_validated → frozen → dependencies_enumerated
          → re_adjudicating → safe_to_delete → content_deleted → audited
```

Any validation, enumeration, re-adjudication, database, blob, backup-manifest, or audit failure moves
the request to a typed failed state before `content_deleted`, or leaves it resumable after content
deletion until audit publication. It never skips a state or reports success early.

Replacement support opens a new belief version referencing retained evidence. No replacement closes
the supported belief without asserting that the real-world fact ended. A deletion tombstone explains
why a closed historical version can no longer be reconstructed.

## Audit minimization

The immutable DeletionAudit retains the authority class/reference when permitted, request and action
times, policy/schema versions, non-identifying scope, counts, internal transition IDs, outcomes,
operator/process identity, and a digest of a content-free audit manifest. It must not retain
prohibited bytes, quotations, identifying locators/text, embeddings, prompts/responses, reversible
ciphertext, or linkable stable content hashes when the authority forbids them.

Every affected recovery checkpoint must be invalidated and physically purged or cryptographically
erased, then replaced by a verified clean checkpoint. The recovery catalog rejects invalidated
manifests before restore; prohibited material may not be restored temporarily and removed later.
Every clean checkpoint records the applicable content-safe deletion-audit identities.

## Admission gate

Until CTR-027, INV-102 and the verified deletion implementation are active, Source policy must reject
any source whose terms can require physical deletion. The refusal reports a coverage limitation and
an actionable licensing option; it does not weaken retention or evidence requirements.
