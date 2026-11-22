import pytest

from earsie.ears import parse
from earsie.rules import QUALITY_RULES, quality
from tests.test_ears import PAPER, SUBJECTS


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
