Feature: Ticket policies
  The policy engine chooses one policy per ticket from earsie.toml and reports
  what the policy still needs.

  @LOC-2.1 @draft
  Scenario: The first matching policy rule wins
    Given earsie.toml has policy rule 1 giving tickets labelled "acceptance" the policy "story"
    And policy rule 2 giving tickets labelled "spec" the policy "spec"
    And a local ticket labelled "acceptance" and "spec"
    When the user runs earsie status on the ticket
    Then the ticket's policy is "story"
    And the reason given is policy rule 1

  @LOC-2.2 @draft
  Scenario: A policy set for a ticket key overrides the policy rules
    Given earsie.toml has a policy rule giving tickets labelled "acceptance" the policy "story"
    And earsie.toml sets the policy "none" for the ticket LOC-9
    And the local ticket LOC-9 is labelled "acceptance"
    When the user runs earsie status on LOC-9
    Then the ticket's policy is "none"
    And the reason given is "set for LOC-9 in earsie.toml"

  @LOC-2.3 @draft
  Scenario: A ticket that matches no policy rule gets the default policy
    Given earsie.toml has policy rules for the labels "acceptance" and "spec" only
    And a local ticket with no labels and no sub-tickets
    When the user runs earsie status on the ticket
    Then the ticket's policy is the one named by default_policy
    And the reason given is "default policy"

  @LOC-2.4 @draft
  Scenario: Missing EARS requirements are reported while none is approved
    Given a local ticket with the policy "story"
    And two draft requirements derived from the ticket
    When the user runs earsie check
    Then the check reports policy-ears-missing for the ticket
    And the finding says that 2 requirements are still draft

  @LOC-2.4 @draft
  Scenario: The finding goes away once a requirement is approved
    Given a local ticket with the policy "story"
    And two draft requirements derived from the ticket
    When the user approves one of the requirements
    And the user runs earsie check
    Then the check reports no policy-ears-missing finding for the ticket

  @LOC-2.5 @draft
  Scenario: A parent ticket and its sub-ticket are evaluated separately
    Given a local ticket with a sub-ticket, so it gets the policy "epic"
    And the sub-ticket is labelled "acceptance", so it gets the policy "story"
    And no requirements are derived from either ticket
    When the user runs earsie status on the parent ticket with --tree
    Then the parent ticket is complete
    And the sub-ticket is incomplete with a policy-ears-missing finding
