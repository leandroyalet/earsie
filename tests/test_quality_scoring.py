"""Scoring: penalties, de-duplication, weights, statuses and the ruleset version."""

import pytest

from earsie.core.quality import (
    DEFAULT_WEIGHTS,
    DIMENSIONS,
    RULESET_VERSION,
    assess,
    ruleset_digest,
    scoring,
    weighted,
)

CLEAN = "When a user signs in, the platform shall record the time within 2 seconds."


def dims(a):
    return {d.name: d.score for d in a.dimensions}


def live(a, rule=None):
    return [i for i in a.issues if not i.suppressed_by and (rule is None or i.rule == rule)]


def test_a_clean_sentence_scores_100_and_passes():
    a = assess(CLEAN)
    assert a.status == "pass"
    assert a.to_dict()["score"] == 100.0
    assert [d.name for d in a.dimensions] == list(DIMENSIONS)
    assert all(d.score == 100 and d.status == "pass" for d in a.dimensions[:5])
    consistency = a.dimension("consistency")
    assert (consistency.status, consistency.score) == ("not_assessed", None)
    assert "related" in consistency.reason


def test_one_vague_term_is_weighted_over_the_assessed_dimensions_only():
    a = assess("When a user signs in, the platform shall show a simple page within 2 seconds.")
    assert dims(a)["ambiguity"] == 84
    # (84*25 + 100*(20+20+15+10)) / 90, consistency left out of the denominator
    assert a.to_dict()["score"] == 95.6
    assert a.dimension("ambiguity").penalty == 16


def test_repeats_of_a_rule_cost_at_most_twice_its_penalty():
    a = assess("The platform shall show a simple, fast and modern page within 2 seconds.")
    assert [i.penalty for i in live(a, "vague-term")] == [16, 8, 8]
    assert dims(a)["ambiguity"] == 100 - 32
    a = assess("The platform shall be simple, fast, modern and robust within 2 seconds.")
    assert [i.penalty for i in live(a, "vague-term")] == [16, 8, 8, 0]


def test_a_longer_match_is_one_issue():
    a = assess("The platform shall retry as appropriate within 2 seconds.")
    assert [i.evidence for i in a.issues] == ["as appropriate"]


def test_overlapping_issues_keep_the_more_severe():
    a = assess("The record shall be properly saved.")
    passive = next(i for i in a.issues if i.rule == "passive-voice")
    assert passive.suppressed_by == "vague-term"
    assert passive.penalty == 0
    assert live(a, "vague-term")[0].penalty == 16


def test_a_subsumed_rule_is_kept_but_not_counted():
    a = assess("The platform shall log errors. The app must notify the admin.")
    obligations = next(i for i in a.issues if i.rule == "multiple-obligations")
    assert (obligations.suppressed_by, obligations.penalty) == ("multiple-sentences", 0)
    assert dims(a)["atomicity"] == 70

    a = assess("The platform shall email and/or send the receipt.")
    joined = next(i for i in a.issues if i.rule == "joined-response")
    assert joined.suppressed_by == "and-or"

    a = assess("The latency shall be low.")
    assert next(i for i in a.issues if i.rule == "missing-threshold").suppressed_by == (
        "unmeasurable"
    )


def test_a_critical_issue_fails_whatever_the_score():
    a = assess("The session timeout is TBD.")
    assert a.score >= 700
    assert a.status == "fail"
    assert [i.rule for i in a.critical] == ["placeholder"]
    assert a.dimension("completeness").status == "fail"


def test_a_low_score_fails():
    a = assess("Easily and quickly optimise it, etc., if possible.", pass_score=95)
    assert a.status == "fail"
    assert assess(CLEAN, pass_score=100).status == "pass"


def test_weights_change_the_overall_score():
    text = "When a user signs in, the platform shall show a simple page within 2 seconds."
    assert assess(text, weights={**DEFAULT_WEIGHTS, "ambiguity": 70}).to_dict()["score"] == 91.7
    only = {d: 0 for d in DIMENSIONS} | {"verifiability": 1}
    assert assess(text, weights=only).to_dict()["score"] == 100.0


def test_a_weight_of_zero_is_reported_but_left_out():
    text = "When a user signs in, the platform shall show a simple page within 2 seconds."
    a = assess(text, weights={**DEFAULT_WEIGHTS, "ambiguity": 0})
    assert a.to_dict()["score"] == 100.0
    assert (a.dimension("ambiguity").score, a.dimension("ambiguity").weight) == (84, 0)


@pytest.mark.parametrize(
    ("pairs", "expected"),
    [
        ([(1, 100), (1, 100), (1, 98), (1, 99)], 993),  # 99.25 rounds up, not to even
        ([(1, 100), (1, 100), (1, 100), (1, 99)], 998),  # 99.75
        ([(3, 100), (3, 100), (3, 99)], 997),  # 99.666...
        ([(1, 0)], 0),
        ([], None),
        ([(0, 50)], None),
    ],
)
def test_the_weighted_mean_rounds_half_up_with_integers(pairs, expected):
    assert weighted(pairs) == expected


def test_empty_text_is_not_assessed():
    a = assess("  ")
    assert (a.status, a.score) == ("not_assessed", None)
    assert all(d.status == "not_assessed" for d in a.dimensions)
    assert a.reason


def test_a_disabled_rule_is_absent_and_listed():
    a = assess("The platform shall be fast.", disabled=["vague-term"])
    assert "vague-term" not in [i.rule for i in a.issues]
    assert scoring(DEFAULT_WEIGHTS, 70, ["vague-term"])["disabled_rules"] == ["vague-term"]


def test_a_dimension_whose_rules_are_all_disabled_is_not_assessed():
    a = assess(CLEAN, disabled=["long-sentence", "too-many-conditions", "nested-conditions",
                                "wordy-phrase"])  # fmt: skip
    assert a.dimension("understandability").status == "not_assessed"
    assert "disabled" in a.dimension("understandability").reason


def test_scoring_is_echoed_in_a_fixed_order():
    s = scoring(DEFAULT_WEIGHTS, 70, ["pronoun", "absolute"])
    assert list(s) == ["weights", "pass_score", "disabled_rules"]
    assert list(s["weights"]) == list(DIMENSIONS)
    assert s["disabled_rules"] == ["absolute", "pronoun"]


def test_the_ruleset_version_changes_with_the_rules():
    """Changing a rule, a penalty, a weight or a word list changes what a score means:
    bump RULESET_VERSION and update the digest pinned here."""
    assert {RULESET_VERSION: ruleset_digest()} == {
        "2": "3e326bb8ba3bd9d5c214e0f29e41f87ea7a5687f4f72262013c20e6c4fb0843d",
    }, "the rules changed: bump RULESET_VERSION and pin the new digest"


def test_assessing_twice_gives_the_same_result():
    text = "If possible, the app should quickly send it and/or log it. See above."
    assert assess(text).to_dict() == assess(text).to_dict()


def test_a_critical_issue_fails_even_in_a_dimension_left_out_of_the_score():
    a = assess("The platform shall.", weights={**DEFAULT_WEIGHTS, "completeness": 0})
    assert a.dimension("completeness").status == "fail"
    assert a.status == "fail"


def test_one_failing_weighted_dimension_fails_the_requirement():
    a = assess("The platform shall be fast and easy, etc., if possible.")
    assert a.score >= 700
    assert a.status == "fail"
    zero = assess(
        "The platform shall be fast and easy, etc., if possible.",
        weights={**DEFAULT_WEIGHTS, "ambiguity": 0},
    )
    assert zero.status == "pass"
