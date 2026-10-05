@ui @video @BEH-036
Feature: A company profile is auditable down to its exact evidence
  A profile is useful only when an analyst can distinguish accepted knowledge from
  unknowns and can inspect the retained evidence behind every material statement.

  Scenario: An analyst traverses an accepted ownership statement to its exact Unicode span
    Given the profile for "Aurora Holdings S.A." contains the accepted statement "Aurora Holdings S.A. owns Northstar Maritime Ltd."
    And the ownership percentage is unknown because the source does not disclose it
    And profile coverage identifies checked, overdue, and unresolved research
    And the statement cites Unicode code-point offsets [16, 65) in the retained text "Intro 😀 café — Aurora Holdings S.A. owns Northstar Maritime Ltd. since 2022."
    When the analyst opens the company profile at "2025-01-31T12:00:00Z"
    Then the accepted statement is presented with confidence and temporal context
    And the ownership percentage is presented as unknown with its reason, never as zero
    And the checked, overdue, and unresolved coverage is visible
    When the analyst asks why the accepted statement is shown
    Then its accepted fact, decision, claim, evidence, document version, source, and completed research run are identifiable
    And exactly the half-open Unicode code-point slice [16, 65) is highlighted in the retained document
