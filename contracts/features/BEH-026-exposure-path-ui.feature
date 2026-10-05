# BEH-026 · Spec: DOM-005 · Owner: apps/web
@ui
Feature: PROFILE exposure paths remain inspectable

  Scenario: Opening an exposure path shows the graph, weakest hop, and its citations
    Given the PROFILE of "Target" has an exposure to "RISK-TOPIC"
    And the exposure has a recorded derivation path and evidence citations
    When an analyst opens the exposure path
    Then the PATH view displays the derivation graph
    And the weakest ownership hop is identified
    And every displayed path citation is available to inspect

  Scenario: A path with unknown ownership remains explicitly indeterminate
    Given an exposure path contains an undisclosed ownership percentage
    When an analyst opens the exposure path
    Then the path displays the 0% to 60% interval
    And the undisclosed hop is labelled as unknown
    And the UI does not present the lower bound as a determinate exposure
