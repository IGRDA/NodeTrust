@BEH-007 @DOM-004 @INV-035 @extraction
Feature: Translation provenance and dual-form judging
  Non-English evidence remains independently inspectable in its source form while a
  translation makes it accessible to an analyst and an entailment judge.

  Scenario: A translated span retains its original text and translation provenance
    Given a Russian evidence span stating "Камаз внёс 160 210 540 руб. в уставный капитал"
    When extraction records its English translation
    Then the evidence retains the exact original text, language, and script
    And it records the translator, translator version, and translation time
    And the English translation does not replace the original span

  Scenario: The judge can assess the same claim against either evidence form
    Given a claim derived from translated Russian evidence
    When judging inputs are prepared
    Then one input contains the original Russian span and is marked "original"
    And one input contains the English translation and is marked "translation"
    And both inputs describe the same claim and qualifiers

  Scenario: A partially supported qualifier cannot be silently retained
    Given a claim that says Company A owns 60 percent of Company B
    And both evidence forms support the ownership relation but not the percentage
    When the judge reports "partially_entailed"
    Then "percentage" is recorded as an unsupported qualifier
    And an entailed verdict with unsupported qualifiers is rejected
    And a partially entailed verdict without unsupported qualifiers is rejected
