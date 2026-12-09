"""The labelled corpus that measures the quality rules: its harness, and the
corpus itself (valid, covering every rule, its report up to date)."""

import pytest

from earsie.core.quality import RULES
from tests import quality_corpus as qc


def case(id_, text, expect=(), related=(), disputed=(), source="written"):
    return qc.Case(id_, source, text, frozenset(expect), tuple(related), frozenset(disputed))


# ---------------------------------------------------------------- counting


def test_tally_counts_each_rule_once_per_text():
    cases = [case("a", "x", ["vague-term"]), case("b", "y", ["vague-term", "absolute"])]
    found = {"a": {"vague-term": "fast"}, "b": {"pronoun": "it"}}
    t = qc.tally(cases, found)
    assert t["vague-term"].tp == [("a", "fast")]
    assert t["vague-term"].fn == ["b"]
    assert t["absolute"].fn == ["b"]
    assert t["pronoun"].fp == [("b", "it")]
    assert t["pronoun"].tp == [] and t["pronoun"].fn == []


def test_tally_has_every_rule_even_unseen_ones():
    assert set(qc.tally([], {})) == set(RULES)


def test_ratio_is_two_decimals_and_a_dash_for_nothing_to_divide():
    assert qc.ratio(6, 7) == "0.86"
    assert qc.ratio(0, 3) == "0.00"
    assert qc.ratio(0, 0) == "—"


def test_findings_count_suppressed_issues_and_take_the_related_texts():
    # "properly" is vague, and inside a passive that it is suppressed by or suppresses:
    # both are found, whichever is counted in the score.
    found = qc.findings(case("a", "The order shall be properly saved."))
    assert {"vague-term", "passive-voice"} <= set(found)
    assert found["vague-term"] == "properly"
    alone = qc.findings(case("b", "The app shall send an e-mail."))
    related = qc.findings(case("c", "The app shall send an e-mail.",
                               related=["The app shall log each email."]))  # fmt: skip
    assert "inconsistent-term" not in alone
    assert "inconsistent-term" in related


# ---------------------------------------------------------------- the file


GOOD = """
[[case]]
id = "w-001"
source = "written"
text = "The app shall be fast."
expect = ["vague-term"]

[[case]]
id = "CHK-001"
source = "earsie"
text = "The app shall send an e-mail."
related = ["The app shall log each email."]
expect = ["inconsistent-term"]
disputed = ["passive-voice"]
note = "One labeller read 'send' as passive."
"""


def test_parse_reads_cases():
    a, b = qc.parse(GOOD)
    assert a == case("w-001", "The app shall be fast.", ["vague-term"])
    assert b.source == "earsie" and b.related == ("The app shall log each email.",)
    assert b.disputed == {"passive-voice"} and b.note.startswith("One labeller")


@pytest.mark.parametrize(
    "change, message",
    [
        (('"vague-term"]', '"vague-terms"]'), "unknown rule 'vague-terms'"),
        (('disputed = ["passive-voice"]', 'disputed = ["passive"]'), "unknown rule 'passive'"),
        (('id = "CHK-001"', 'id = "w-001"'), "duplicate id 'w-001'"),
        (('related = ["The app shall log each email."]\n', ""), "consistency label"),
        (('source = "written"', 'source = "web"'), "source must be"),
        (('text = "The app shall be fast."\n', ""), "needs text"),
    ],
)
def test_parse_refuses_a_broken_corpus(change, message):
    with pytest.raises(qc.CorpusError, match=message):
        qc.parse(GOOD.replace(*change))


# ---------------------------------------------------------------- the report


def test_report_lists_rules_totals_and_each_disagreement():
    cases = qc.parse(GOOD)
    text = qc.report(cases)
    assert text == qc.report(cases)  # the same bytes every time
    assert "| `vague-term` | ambiguity | issue | 1 | 1 | 1 | 0 | 0 | 1.00 | 1.00 | 0 |" in text
    assert "| `passive-voice` | completeness | potential | 0 | 0 | 0 | 0 | 0 | — | — | 1 |" in text
    assert "2 texts" in text
    assert "ruleset version" in text.lower()


def test_report_names_false_positives_with_their_evidence_and_false_negatives():
    cases = [case("w-1", "The app shall be fast.", []), case("w-2", "The app shall be OK.",
                                                             ["vague-term"])]  # fmt: skip
    text = qc.report(cases)
    assert '`vague-term` w-1: "fast"' in text
    assert "`vague-term`: w-2" in text


# ---------------------------------------------------------------- the corpus


@pytest.fixture(scope="module")
def corpus():
    return qc.load()


def test_the_corpus_covers_every_rule_with_five_positives(corpus):
    positives = {r: sum(r in c.expect for c in corpus) for r in RULES}
    assert {r: n for r, n in positives.items() if n < 5} == {}


def test_the_corpus_has_clean_texts_and_both_sources(corpus):
    assert sum(not c.expect for c in corpus) >= 30
    assert {c.source for c in corpus} == {"written", "earsie"}


def test_the_report_is_up_to_date(corpus):
    assert qc.REPORT.read_text(encoding="utf-8") == qc.report(corpus), (
        "the quality rules or the corpus changed: run "
        "'uv run python -m tests.quality_corpus --write' and commit tests/corpus/REPORT.md"
    )
