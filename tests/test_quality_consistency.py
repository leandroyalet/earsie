"""Consistency: checked only against related requirements."""

from earsie.core.quality import assess


def issues(a, rule):
    return [i for i in a.issues if i.rule == rule]


SERVE = "While the vault is sealed, the platform shall serve secrets."
REFUSE = "While the vault is sealed, the platform shall not serve secrets."


def test_opposite_responses_under_the_same_conditions_conflict_both_ways():
    a = assess(SERVE, related=[("PLAT-002", REFUSE)])
    b = assess(REFUSE, related=[("PLAT-001", SERVE)])
    for x, other in ((a, "PLAT-002"), (b, "PLAT-001")):
        (issue,) = issues(x, "conflicting-response")
        assert (issue.kind, issue.severity) == ("issue", "critical")
        assert other in issue.message
        assert x.status == "fail"
        assert x.dimension("consistency").score == 40


def test_the_modal_verb_does_not_hide_a_conflict():
    a = assess(
        "The platform must log logins.", related=[("X", "The platform shall not log logins.")]
    )
    assert issues(a, "conflicting-response")


def test_different_conditions_do_not_conflict():
    other = "While the vault is open, the platform shall not serve secrets."
    assert not issues(assess(SERVE, related=[("X", other)]), "conflicting-response")


def test_different_numbers_are_a_potential_conflict():
    a = assess(
        "When a user signs in, the platform shall respond within 2 seconds.",
        related=[("X", "When a user signs in, the platform shall respond within 5 seconds.")],
    )
    (issue,) = issues(a, "conflicting-value")
    assert (issue.kind, issue.severity) == ("potential", "high")


def test_the_same_term_spelt_differently():
    a = assess(
        "When a sign-in fails, the platform shall log the attempt.",
        related=[("X", "When a sign in succeeds, the platform shall record the time.")],
    )
    (issue,) = issues(a, "inconsistent-term")
    assert issue.evidence == "sign-in"
    assert "'sign in'" in issue.message
    a = assess(
        "The platform shall send an e-mail to the owner.",
        related=[("X", "The platform shall store each email for 30 days.")],
    )
    assert [i.evidence for i in issues(a, "inconsistent-term")] == ["e-mail"]


def test_unrelated_requirements_are_consistent_and_assessed():
    a = assess(SERVE, related=[("X", "The platform shall log logins."), ("Y", "")])
    d = a.dimension("consistency")
    assert (d.status, d.score) == ("pass", 100)
    assert d.reason == "no conflict detected among 2 requirements"


def test_a_single_requirement_is_not_assessed_for_consistency():
    d = assess(SERVE).dimension("consistency")
    assert (d.status, d.score) == ("not_assessed", None)
