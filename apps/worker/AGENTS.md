# apps/worker

Capability-specific runners make the trust boundary in
[ARC-003](../../docs/architecture.md) real processes.

| Runner | Network | Database | Mailbox/output ownership |
|---|---|---|---|
| `planner` | configured planning-model endpoints; **no source fetch** | RLS-scoped read-only Planner role | publishes `ResearchTask`; reads only outcome references |
| `research-worker` | Source port and configured extraction-model endpoint | **no credentials or handle** | Researcher consumes tasks/publishes `EvidencePack`; Extractor publishes validated ClaimSet payloads |
| `claimset-signer` | **none** | **none** | consumes validated payloads; publishes RFC 8785/Ed25519 signed ClaimSets |
| `committer` | **allowlisted judge-model endpoints only** | commit functions and allowlisted reads | verifies signed ClaimSets; commits decisions/facts/outbox; records follow-ups |

A separate `projector` process drains the outbox into Neo4j.

The Planner must never receive fetched bytes or evidence text. Researcher and Extractor startup must
fail if any database URL, socket, client capability, or generic Producer DB role is present. The
Committer must fail if arbitrary DNS/HTTP, search, URL fetch, or Source-port capability is available.

Mailbox ownership and atomic publication follow
[ARC-010](../../docs/architecture.md). Only the signer can
write a signed ClaimSet publish location; only the Committer can consume it. Invalid signatures,
unknown/revoked keys, recording misses, and insufficient evidence produce deterministic typed
outcomes, never a human-review queue.

Each handoff is a complete typed mailbox root mounted only into its adjacent producer/consumer;
there is no generic shared mailbox root. Retry checkpoints use a separate writable operational
root. The signer alone receives its key ID and unencrypted PKCS#8 private-key file. The Committer
receives only the frozen RunConfig path/hash and constructs the public verifier from its embedded
public-key manifest; signer private material must never enter that process.

The Committer's declared restricted-model-proxy origin must exactly match credential-free
`HTTP_PROXY` and `HTTPS_PROXY`. Its bounded `NO_PROXY` names only required internal services;
lower-case/broader proxy variables, direct upstream DNS, Source access, and arbitrary URL fetching
remain startup or topology failures.

Do not add a mode that merges these capabilities “for convenience in development.” The boundary is
the security property.
