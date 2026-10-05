# OPS-007 — GCS-primary completed-run recovery

**Spec:** OPS-007 · **Status:** Accepted · **Owner:** `packages/storage` ·
**Enforced at:** recovery schema, `SECURITY DEFINER` completion gate, GCS target port, and
offline recovery tests · **ADR:** [architecture](../architecture.md)

**Supersedes:** [OPS-006](OPS-006-completed-run-recovery.md) · **Behaviour:** BEH-035 ·
**Invariant:** INV-103

## Guarantee

`completed` means that the authoritative PostgreSQL state, retained artifacts, and a closed
recovery manifest have been independently retained in the approved EU Google Cloud Storage target.
The target covers process/container failure, PostgreSQL/Colima volume loss, and loss of the primary
host disk. A local directory is a temporary workspace only: it is not durable recovery evidence and
does not need to be a distinct encrypted disk.

## Completion protocol

1. Keep the run in `checkpointing` while the accepted transaction, outbox boundary, PostgreSQL
   archive, retained artifact set, deletion control, and compatibility checks close.
2. Validate the configured bucket before any write: it must be the approved project/bucket in `EU`,
   with public-access prevention, uniform bucket-level access, and object versioning enabled.
3. Create every content object only when absent (`if_generation_match=0`), record its exact
   generation, and read that generation back to verify SHA-256 and size.
4. Create one closed manifest object last. It names every required content object and generation;
   without it, a prefix is not a recovery checkpoint.
5. Call the `SECURITY DEFINER` completion function. It rejects absent target policy, a missing or
   duplicate object generation, missing read-back proof, a non-final manifest, and every legacy
   local-only checkpoint proof.

Neither a bucket name, a local copy, an object prefix, nor an operator assertion can satisfy this
protocol. Interrupted publications may leave immutable unreferenced objects; normal recovery never
selects or deletes them.

## Restore

Restore discovers only bounded `checkpoints/<checkpoint-id>/manifest.json` candidates, selects the
newest valid non-invalidated closed manifest, and materializes only its referenced exact object
generations into a fresh local workspace. It then verifies archive/artifact/deletion control,
migration/config compatibility, PostgreSQL state, and rebuilds Neo4j from event zero. A failure in
any step leaves the destination non-authoritative and does not advertise completion.

## Credentials and cost controls

The runtime uses Google ADC with short-lived service-account impersonation; it never uses a checked
in service-account key. Publisher authority is limited to bucket metadata, object create, and object
read. Restore authority is limited to bucket metadata, object list, and object read. Neither role
has delete, overwrite, IAM, or bucket-administration permission.

Default tests use fakes and make no GCS calls. A real drill is explicit, bounded to a tiny synthetic
checkpoint, and records only non-secret aggregate proof. Lifecycle deletion, Bucket Lock, CMEK, and
data-access audit logging are separate cost/retention decisions.
