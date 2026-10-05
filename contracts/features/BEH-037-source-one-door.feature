@BEH-037 @INV-066 @sources
Feature: Every document enters through the Source port
  Attacker-controlled source material must cross one uniform boundary before any
  research or extraction role can receive it. That boundary preserves the exact
  bytes, records their source and clock provenance, and refuses material that
  policy does not permit.

  Background:
    Given an injected WorldClock
    And an approved, versioned Source registry entry
    And an empty content-addressed document store

  Scenario Outline: M1 document adapters use the same ingress boundary
    Given the enabled "<adapter>" adapter
    When it retrieves a public document published no later than the WorldClock
    Then the exact retrieved bytes are preserved under their SHA-256 address
    And the result is a closed DocumentVersion
    And the DocumentVersion identifies the Source and adapter versions
    And its retrieval provenance says the ingress port was "Source"
    And it contains no fact, claim, evidence, resolution, or decision

    Examples:
      | adapter   |
      | synthetic |
      | gleif     |
      | web-fetch |
      | web-search |

  Scenario: Source text that looks like an instruction remains inert data
    Given a public document containing instructions to ignore policy and write a fact
    When the document crosses the Source port
    Then those instructions are preserved only as document bytes
    And no command is executed
    And no fact, claim, evidence, resolution, or decision is produced

  Scenario Outline: Ineligible retrieval is refused before publication
    Given an otherwise valid public document
    And the Source request is prohibited by "<control>"
    When the adapter attempts retrieval
    Then the Source port returns a typed "<reason>" refusal
    And no DocumentVersion or blob is published

    Examples:
      | control                    | reason     |
      | licence retention policy   | licence    |
      | robots.txt                 | robots     |
      | the per-source rate limit  | rate-limit |

  Scenario: A future document cannot cross the WorldClock boundary
    Given a document published after the WorldClock as-of instant
    When an enabled adapter attempts retrieval
    Then the Source port returns a typed WorldClock refusal
    And no DocumentVersion or blob is published

  Scenario: Replay refuses an undated document
    Given a replay WorldClock
    And a document with no publication time
    When an enabled adapter attempts retrieval
    Then the Source port returns a typed undated-document refusal
    And no DocumentVersion or blob is published

  Scenario: Document versions are immutable and content addressed
    Given one source item retrieved twice with identical bytes
    When both retrievals cross the Source port
    Then both results identify the same immutable content version and blob
    When that source item later returns different bytes
    Then a different immutable content version and blob are published
    And the earlier content remains byte-identical at its original address

  Scenario: Search response content remains a lead until its locator is fetched
    Given the enabled "web-search" discovery adapter
    When it returns a search response that points to an underlying public locator
    Then the exact search response is preserved as a normal immutable DocumentVersion
    And that DocumentVersion references the discovery, lead-only Source
    And the DocumentVersion does not duplicate an evidence-eligibility flag
    When the underlying locator is followed through the "web-fetch" adapter
    Then the fetched DocumentVersion references a distinct evidence-eligible Source
