Feature: Gherkin checks
  earsie checks the structure of scenarios and links them to requirements by tag.

  @LOC-3.1 @draft
  Scenario: A scenario without a Then step is an error
    Given a feature file with a scenario whose steps are "Given a" and "When b"
    When the user runs earsie check
    Then the check reports gherkin-no-then for that scenario
    And earsie exits with status 1

  @LOC-3.2 @draft
  Scenario: A tag naming an unknown requirement is an error
    Given a scenario tagged @ENG-99.1
    And no requirement ENG-99.1 in the repo
    When the user runs earsie check
    Then the check reports gherkin-unknown-requirement for that scenario

  @LOC-3.4 @LOC-3.5 @draft
  Scenario: Approving a file keeps the draft tag of a scenario with errors
    Given a feature file with a valid draft scenario "a"
    And a draft scenario "b" tagged with an unknown requirement
    When the user runs earsie approve on the file
    Then scenario "a" no longer has the draft tag
    And scenario "b" still has the draft tag
