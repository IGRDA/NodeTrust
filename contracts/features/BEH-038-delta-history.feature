@ui @video @BEH-038
Feature: DELTA history explains when and why knowledge changed
  A one-day history is auditable only when an analyst can distinguish when a fact
  held in the world from when NodeTrust discovered or reinterpreted it.

  Scenario: Source discovery and interpretation changes remain visibly distinct
    Given a one-day belief-time history contains a fact discovered from new evidence
    And the discovered fact became effective in the world before it was detected
    And the same history contains a fact reinterpreted under a new policy without new evidence
    And every change cites retained evidence and reports research coverage
    When the analyst opens the entity's change history for that day
    Then each change is presented as a separate card
    And each card labels world effective time separately from belief detection time
    And the source-driven card identifies new evidence as its cause
    And the interpretation-driven card identifies policy change and does not claim new evidence
    And the policy and extractor versions responsible for each interpretation are visible
    When the analyst follows a change's evidence citation
    Then the cited fact, evidence, document version, and source are identifiable
    And exactly the cited half-open Unicode code-point span is highlighted in the retained document
    And checked, overdue, and unresolved coverage remains visible

  Scenario: A covered day with no supported change is not presented as complete silence
    Given no supported change was found in the selected one-day interval
    And coverage identifies checked, overdue, and unresolved research
    When the analyst opens the entity's change history for that day
    Then an explicit no-supported-change state is shown instead of an empty list
    And checked, overdue, and unresolved coverage remains visible
