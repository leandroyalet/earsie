Feature: Tickets from the CLI

  @LOC-2.6 @draft
  Scenario Outline: Creating a ticket in a tracker without --yes sends nothing
    Given credentials for <tracker> are set
    When the user runs earsie ticket create <tracker> with the title "Refunds" and no --yes option
    Then the CLI shows the title "Refunds"
    And the CLI says that nothing was sent
    And no request reaches <tracker>

    Examples:
      | tracker |
      | linear  |
      | github  |
