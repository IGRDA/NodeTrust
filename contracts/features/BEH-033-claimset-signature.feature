@BEH-033 @INV-064 @ARC-005 @ADR-0052 @orchestration
Feature: A ClaimSet is authenticated before its payload is parsed
  Producer artifacts cross a detached, content-addressed mailbox. The Committer
  treats the envelope as bounded untrusted metadata and does not parse ClaimSet
  content until the exact protected bytes have passed key and signature checks.

  Scenario: A valid detached ClaimSet is exposed only after every integrity check
    Given an RFC 8785 ClaimSet payload containing unjudged evidence proposals
    And a closed envelope signed with an active Ed25519 key
    When the Committer verifies the mailbox artifact
    Then it verifies the protected projection before parsing the payload
    And it verifies the payload digest, closed payload, references, and semantic digest
    And only then exposes a VerifiedClaimSet

  Scenario Outline: Unauthenticated content never reaches the payload parser
    Given a detached ClaimSet with "<failure>"
    When the Committer verifies the mailbox artifact
    Then the artifact is rejected with a typed safe reason
    And the ClaimSet payload has not been parsed
    And no untrusted payload content appears in the rejection

    Examples:
      | failure                    |
      | a tampered signature       |
      | an unknown key             |
      | a key outside its validity |
      | a revoked key              |
      | a substituted algorithm    |
      | a substituted artifact type |
      | an unknown envelope field  |

  Scenario: A retired key verifies only artifacts recorded inside its validity interval
    Given a retired key overlaps a newly active key during rotation
    When an artifact recorded inside the retired key interval is verified
    Then its signature is accepted
    When an artifact recorded outside that interval is verified
    Then it is rejected before payload parsing

  Scenario: Payload tampering is rejected before JSON parsing
    Given a correctly signed protected envelope
    But the detached payload bytes no longer match its digest and size
    When the Committer verifies the mailbox artifact
    Then the artifact is rejected before payload parsing

  Scenario: Duplicate JSON keys cannot change authenticated meaning
    Given a correctly signed artifact whose payload repeats a JSON member name
    When the Committer verifies the mailbox artifact
    Then duplicate-key parsing rejects it
    And no ClaimSet is exposed

  Scenario Outline: Artifact references remain beneath a bounded mailbox root
    Given an artifact reference containing "<hazard>"
    When the Committer resolves it
    Then resolution fails before envelope or payload parsing

    Examples:
      | hazard                |
      | path traversal        |
      | an absolute path      |
      | a symlink             |
      | an oversized envelope |
      | an oversized payload  |

  Scenario: Mailbox publication is atomic and content addressed
    Given publication fails before its atomic rename
    When another actor lists ready artifacts
    Then no partial artifact is visible as ready
    When the same complete artifact is published repeatedly
    Then one immutable content-addressed ready entry exists

  Scenario: One actor owns an entity while unrelated entities proceed
    Given two ready jobs for one entity and one job for another entity
    When two workers claim work concurrently
    Then at most one worker owns the first entity
    And the unrelated entity may proceed
    And releasing a lease makes its job ready again

  Scenario: Scheduler concurrency is bounded and replay ordering is stable
    Given jobs arrive in duplicate and different orders
    When concurrent mode executes them
    Then the global semaphore and one-job-per-entity bound are never exceeded
    When deterministic mode executes the same jobs repeatedly with one seed
    Then the unique jobs run in the same stable order

  Scenario: Replay has no live fallback
    Given exact local source and model recordings
    When replay requests a known request hash
    Then it returns only the matching recording
    When replay requests an unknown request hash
    Then it records an explicit incomplete recording miss
    And it performs no network call
