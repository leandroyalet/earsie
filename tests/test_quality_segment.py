"""Notation-neutral segmentation: the same parts whether or not a sentence is EARS."""

import pytest

from earsie.core.quality import DIMENSIONS, RULES, segment


def test_a_leading_and_a_trailing_condition_segment_alike():
    ears = segment("When a user signs in, the platform shall record the time.")
    prose = segment("The platform records the time when a user signs in.")
    assert ears.conditions == prose.conditions == ("a user signs in",)
    assert "signs in" not in ears.main
    assert "signs in" not in prose.main
    assert ears.predicate == "record the time"
    assert prose.predicate == "records the time"


def test_every_modal_counts_alike():
    for modal in ("shall", "must", "should", "will", "needs to", "has to"):
        s = segment(f"The platform {modal} record the time.")
        assert s.predicate == "record the time", modal
        assert not s.actor_missing


def test_text_is_whitespace_normalised():
    s = segment("  The platform\r\n shall\tlog   errors. ")
    assert s.text == "The platform shall log errors."
    assert s.sentences == ("The platform shall log errors.",)


def test_an_imperative_or_a_bare_modal_has_no_actor():
    assert segment("Send a receipt.").actor_missing
    assert segment("Shall log errors.").actor_missing
    assert segment("When a payment fails, shall log it.").actor_missing
    assert not segment("Record retention is ten years.").actor_missing
    assert not segment("The platform shall log errors.").actor_missing


def test_where_is_a_condition_only_at_the_start_or_after_a_comma():
    assert segment("The page where users log in shall load.").conditions == ()
    assert segment("Where a printer is attached, the app shall print receipts.").conditions == (
        "a printer is attached",
    )
    assert segment("The app shall print receipts, where a printer is attached.").conditions == (
        "a printer is attached",
    )


def test_several_leading_clauses_and_then():
    s = segment(
        "While the vault is sealed, when a request arrives, if the token is stale, "
        "then the platform shall reject the request."
    )
    assert s.conditions == ("the vault is sealed", "a request arrives", "the token is stale")
    assert s.main == "the platform shall reject the request"


def test_a_condition_with_its_own_commas_stays_whole():
    s = segment("While the vault is sealed, locked, or archived, the platform shall refuse reads.")
    assert s.conditions == ("the vault is sealed, locked, or archived",)
    assert s.main == "the platform shall refuse reads"


def test_if_then_without_a_comma():
    s = segment("If the disk is full then the platform shall alert the operator.")
    assert s.conditions == ("the disk is full",)
    assert s.main == "the platform shall alert the operator"


def test_no_comma_before_the_subject_is_not_a_missing_actor():
    s = segment("When a user signs in the platform shall record the time.")
    assert not s.actor_missing
    assert s.predicate == "record the time"


def test_a_parenthetical_condition_after_the_modal():
    s = segment("The platform shall, when a user signs in, record the time.")
    assert s.conditions == ("a user signs in",)
    assert s.predicate == "record the time"


def test_a_word_that_merely_contains_a_keyword_is_not_one():
    assert segment("The platform shall log whenever-style events.").conditions == ()
    assert segment("The platform shall show the iffy rows.").conditions == ()


def test_several_sentences():
    s = segment("The platform shall log errors. It must alert the admin.")
    assert s.sentences == ("The platform shall log errors.", "It must alert the admin.")
    assert s.predicate == "log errors It must alert the admin"


def test_empty_text():
    s = segment("   ")
    assert (s.text, s.sentences, s.conditions, s.main, s.predicate) == ("", (), (), "", "")
    assert not s.actor_missing


def test_every_rule_belongs_to_exactly_one_known_dimension():
    for rule in RULES.values():
        assert rule.dimension in DIMENSIONS
    dims = {name: [r for r, v in RULES.items() if v.dimension == name] for name in DIMENSIONS}
    assert sorted(r for rules in dims.values() for r in rules) == sorted(RULES)
    assert all(dims.values()), "every dimension has at least one rule"


@pytest.mark.parametrize("rule", sorted(RULES))
def test_every_rule_explains_itself_and_points_to_a_review_area(rule):
    r = RULES[rule]
    assert r.kind in ("issue", "potential")
    assert r.severity in ("critical", "high", "medium", "low")
    assert r.message and r.review
