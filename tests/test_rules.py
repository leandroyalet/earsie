import pytest

from earsie.core.ears import parse
from earsie.core.rules import QUALITY_RULES, quality
from tests.test_ears import PAPER, PAPER_TABLE, SUBJECTS


def rules(text, **kw):
    return [f.rule for f in quality(parse(text, SUBJECTS), **kw)]


@pytest.mark.parametrize(("text", "_pattern"), PAPER)
def test_paper_examples_raise_no_quality_findings(text, _pattern):
    assert rules(text) == []


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ("The platform shall provide a user-friendly dashboard.", "vague-term"),
        (
            "The platform shall log the event and the platform shall notify the user.",
            "multiple-shall",
        ),
        ("The platform shall email and/or text the user.", "joined-response"),
        (
            "When an order is placed, the platform shall save the order and send a receipt.",
            "joined-response",
        ),
        ("The platform shall respond quickly.", "unmeasurable"),
        ("The platform shall encrypt backups where feasible.", "escape-clause"),
        ("The platform shall not expose customer email addresses.", "negative-ubiquitous"),
        ("When a file is uploaded, the platform shall scan it.", "pronoun"),
        ("When a payment fails, the platform shall ensure the failure is logged.", "passive-voice"),
    ],
)
def test_each_rule_fires(text, rule):
    assert rule in QUALITY_RULES
    assert rules(text) == [rule]


def test_number_satisfies_unmeasurable():
    assert rules("The platform shall respond quickly, within 200 ms.") == []


def test_negative_with_condition_is_not_flagged():
    assert rules("While the vault is sealed, the platform shall not serve secrets.") == []


def test_passive_with_actor_is_not_flagged():
    assert rules("The platform shall ensure each refund is approved by a manager.") == []


def test_passive_in_a_condition_is_not_flagged():
    assert rules("When reverse thrust is commanded, the platform shall open the valve.") == []


def test_heuristic_rules_are_low_confidence():
    p = parse("The platform shall ensure the failure is logged.", SUBJECTS)
    assert [f.confidence for f in quality(p)] == ["low"]


def test_vague_list_is_editable():
    text = "The platform shall show a snappy and simple page."
    assert rules(text) == ["vague-term"]
    assert rules(text, vague_ignore=["simple"]) == []
    found = quality(parse(text, SUBJECTS), vague_extra=["snappy"])
    assert "'snappy'" in found[0].message and "'simple'" in found[0].message


@pytest.mark.parametrize(("text", "_pattern", "expected"), PAPER_TABLE)
def test_paper_table_quality(text, _pattern, expected):
    assert rules(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "The platform shall send the invoice when the order ships.",
        "While the door is open when the alarm sounds, the platform shall lock the vault.",
        "When a card is inserted if the card is expired, the platform shall reject the card.",
    ],
)
def test_misplaced_clause(text):
    found = quality(parse(text, SUBJECTS))
    assert [f.rule for f in found] == ["misplaced-clause"]
    assert found[0].confidence == "low"


def test_properly_separated_clauses_are_not_misplaced():
    assert rules("While the door is open, when the alarm sounds, the platform shall lock it.") == [
        "pronoun"
    ]
    assert rules("Where a reader is fitted, the platform shall show where the files live.") == []


@pytest.mark.parametrize(
    "text",
    [
        "The platform shall show the summary and report.",
        "The platform shall store the name and address.",
        "The platform shall keep an audit log and record of changes.",
        "When a job ends, the platform shall publish the result, status and log.",
    ],
)
def test_nouns_that_look_like_verbs_are_not_joined_actions(text):
    assert rules(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "The platform shall save the order and log the event.",
        "The platform shall validate the token, then notify admins.",
        "The platform shall close the session or lock 2 accounts.",
    ],
)
def test_joined_actions_are_still_found(text):
    assert rules(text) == ["joined-response"]


@pytest.mark.parametrize(
    "text",
    [
        "When a user signs out, the platform shall clear the session cache.",
        "While in normal mode, the platform shall accept new orders.",
    ],
)
def test_ordinary_words_are_not_vague(text):
    assert rules(text) == []


def test_shall_inside_a_hyphenated_word_is_not_a_second_shall():
    text = "If a sentence has no modal verb, then the platform shall report an ears-no-shall error."
    assert rules(text) == []
    assert rules("The platform shall log each ears-if-then error.") == []
    p = parse("The no-shall flag shall be ignored by the platform.", SUBJECTS)
    assert p.findings[0].rule == "ears-subject"  # 'no-shall' is not read as the modal verb
