"""The word-level detectors of core/rules.py, shared by `check` and the quality engine.

Each returns (start, end, fragment) spans into the text it is given; guards that
depend on the whole requirement (a digit anywhere, the EARS response) stay with
the caller.
"""

from earsie.core import rules


def fragments(spans):
    return [f for _, _, f in spans]


def test_spans_point_into_the_text():
    text = "The app shall be fast and easy, etc."
    for start, end, fragment in rules.vague(text):
        assert text[start:end] == fragment


def test_vague_finds_each_term():
    assert fragments(rules.vague("fast and easy, etc.")) == ["fast", "easy", "etc"]


def test_vague_honours_extra_and_ignore():
    assert fragments(rules.vague("a snappy and simple page", extra=["snappy"])) == [
        "snappy",
        "simple",
    ]
    assert fragments(rules.vague("a simple page", ignore=["SIMPLE"])) == []
    assert fragments(rules.vague("a simple page", ignore=["simple"], extra=[])) == []


def test_vague_prefers_the_longest_term():
    assert fragments(rules.vague("retry as appropriate")) == ["as appropriate"]


def test_unmeasurable_leaves_the_digit_guard_to_the_caller():
    assert fragments(rules.unmeasurable("respond quickly within 200 ms")) == ["quickly"]


def test_escapes_and_pronouns_and_and_or():
    assert fragments(rules.escapes("encrypt backups where feasible")) == ["where feasible"]
    assert fragments(rules.pronouns("scan it and store them")) == ["it", "them"]
    assert fragments(rules.and_or("email and/or text the user")) == ["and/or"]


def test_joined_controls_noun_verb_homographs():
    assert fragments(rules.joined("the summary and report")) == []
    assert fragments(rules.joined("save the order and send a receipt")) == ["and send"]
    assert fragments(rules.joined("save the order and report the total")) == ["and report"]


def test_passive_needs_no_actor_after_it():
    assert fragments(rules.passive("ensure the failure is logged")) == ["is logged"]
    assert fragments(rules.passive("ensure each refund is approved by a manager")) == []


def test_sentence_spans_skip_abbreviations():
    text = "Log errors, e.g. timeouts. Then alert the admin."
    assert fragments(rules.sentence_spans(text)) == [
        "Log errors, e.g. timeouts.",
        "Then alert the admin.",
    ]
    assert len(rules.sentence_spans("One sentence only.")) == 1
    assert rules.sentence_spans("") == []


def test_condition_joins():
    assert fragments(rules.condition_joins("a user signs in and the session is new, or idle")) == [
        "and",
        ",",
        "or",
    ]
