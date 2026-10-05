# BEH-027 · Spec: DOM-005 · Owner: apps/web
@ui
Feature: PROFILE renders exposure as an honest interval

  Scenario: A determinate exposure shows equal lower and upper bounds
    Given "Target" has a fully evidenced 60% exposure to "RISK-TOPIC"
    When an analyst views the PROFILE exposure summary
    Then the lower bound is displayed as 60%
    And the upper bound is displayed as 60%

  Scenario: An indeterminate exposure does not become a point estimate
    Given "Target" has an exposure lower bound of 0% and upper bound of 60%
    And the ownership segment is not disclosed
    When an analyst views the PROFILE exposure summary
    Then the summary is labelled indeterminate
    And both 0% and 60% are displayed
    And the unknown ownership reason is displayed
