@BEH-035 @OPS-007 @INV-020 @INV-021 @INV-032 @INV-068 @INV-103 @storage @recovery
Feature: A completed run restores and an interrupted run replays
  Completion is advertised only after authoritative PostgreSQL state and every
  retained artifact have a verified closed checkpoint in the approved EU GCS
  recovery target. An incomplete attempt remains replayable, never complete.

  Scenario: Accepted knowledge and its outbox event commit atomically
    Given a verified signed ClaimSet and its closed CommitBatch
    And every accepted fact references an entailed judged EvidenceSpan
    When the Committer invokes the SECURITY DEFINER commit function
    Then the decision, evidence link, fact version, and outbox event commit together
    And no application role receives direct table DML

  Scenario: Semantic replay does not duplicate authoritative state
    Given a committed semantic artifact and semantic claim key
    When a replay RunEnvelope with a new run id commits the same semantics
    Then no duplicate fact version, decision, evidence link, or outbox event is created

  Scenario: Bitemporal and evidence constraints fail closed
    Given accepted fact history exists for one fact identity
    When a commit proposes an overlapping belief interval
    Then the whole transaction is rejected
    When a commit proposes an accepted fact without entailed retained evidence
    Then the whole transaction is rejected
    And deleting evidence referenced by a fact is restricted

  Scenario: Completion requires the accepted recovery failure domain
    Given the run is checkpointing after its knowledge and outbox are durable
    When the configured GCS target lacks approved EU location or bucket protections
    Then the run remains checkpointing with an actionable recovery error
    When every archive and immutable artifact object is created only when absent
    And every object generation is read back with matching sizes and digests
    And the closed manifest is conditionally created last
    Then only the SECURITY DEFINER transition may advertise the run as completed

  Scenario Outline: A checkpoint fault before completion never advertises an unrecoverable run
    Given a run is creating its recovery checkpoint
    When failure is injected "<fault_point>"
    Then no unverified manifest is selectable for restore
    And the run is not completed
    And retry reports the next actionable checkpoint step

    Examples:
      | fault_point                         |
      | after ClaimSet publication          |
      | after database and outbox commit    |
      | during archive creation             |
      | during cloud content publication    |
      | after manifest publication          |

  Scenario: Projection failure does not turn Neo4j into a second system of record
    Given a run has a verified published checkpoint and is completed
    When failure is injected before graph projection completion
    Then PostgreSQL and the retained checkpoint remain authoritative
    And retry rebuilds Neo4j from outbox event zero

  Scenario: Restore selects only a valid non-invalidated published checkpoint
    Given the newest published checkpoint has verified EU GCS target protections
    And every selected GCS content object is read at its recorded exact generation
    And it has a verified deletion catalog, compatibility, archive, artifacts, and outbox position
    When recovery restores it onto an empty authoritative store
    Then accepted facts and retained evidence have zero loss
    And immutable artifact digests match the checkpoint
    And the run is finalized from checkpointing to completed
    And Neo4j is rebuilt from outbox event zero with semantic equality

  Scenario: Interrupted work creates a new replay attempt
    Given a run has durable inputs but no valid published checkpoint
    When recovery resumes the work
    Then the interrupted run is never promoted to completed
    And a new replay RunEnvelope references the interrupted attempt
    And semantic commit idempotency prevents duplicate knowledge or outbox events
