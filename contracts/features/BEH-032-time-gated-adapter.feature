Feature: A time-gated adapter refuses unavailable documents
  Every runtime document candidate is evaluated against an explicitly injected WorldClock.
  Publication at the boundary is available, publication after it is refused, and replay
  refuses an undated candidate because its availability cannot be proved.

  Scenario Outline: A future document is refused in every runtime clock mode
    Given an injected "<mode>" WorldClock at "2026-06-15T12:00:00Z" with "<provenance>" provenance
    When the Source gate checks a document published at "2026-06-15T12:00:01Z"
    Then the document is refused with reason "published_after_as_of"

    Examples:
      | mode      | provenance |
      | live      | injected   |
      | replay    | recording  |
      | synthetic | scenario   |

  Scenario: A document published exactly at the boundary is available
    Given an injected "replay" WorldClock at "2026-06-15T12:00:00Z" with "recording" provenance
    When the Source gate checks a document published at "2026-06-15T12:00:00Z"
    Then the document is eligible for Source processing

  Scenario: Replay refuses an undated document
    Given an injected "replay" WorldClock at "2026-06-15T12:00:00Z" with "recording" provenance
    When the Source gate checks an undated document
    Then the document is refused with reason "undated_replay"

  Scenario: A runtime MCP implementation has no time-gate exemption
    Given an injected "replay" WorldClock at "2026-06-15T12:00:00Z" with "recording" provenance
    And a runtime MCP result entered through a Source adapter
    When the Source gate checks a document published at "2026-06-16T00:00:00Z"
    Then the document is refused with reason "published_after_as_of"

  Scenario: Missing injected time fails closed
    When a WorldClock contract without an as_of value is loaded
    Then WorldClock construction fails instead of consulting the ambient wall clock
