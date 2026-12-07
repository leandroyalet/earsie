"""earsie compare: a ticket or text against what it was rewritten into."""

import json

from earsie.core.compare import prose
from tests.conftest import run

DESCRIPTION = "Refunds over 500 EUR should be processed quickly if possible."
FIRST = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."
SECOND = "When a refund is approved, the billing app shall pay the refund within 2 days."


def data(r):
    return json.loads(r.stdout)


def ticket(description=DESCRIPTION, *texts):
    r = run("ticket", "create", "local", "--title", "Refunds", "--description", description)
    assert r.exit_code == 0, r.output
    for text in texts:
        r = run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", text)
        assert r.exit_code == 0, r.output


def test_a_ticket_against_its_derived_requirements(repo):
    ticket(DESCRIPTION, FIRST, SECOND)
    r = run("compare", "loc-1", "--json")
    out = data(r)
    assert r.exit_code == 0, r.stdout
    rel = out["relationship"]
    assert rel["type"] == "one-to-many"
    assert rel["original"]["kind"] == "ticket" and rel["original"]["id"] == "LOC-1"
    assert len(rel["original"]["hash"]) == 7
    assert [(t["id"], t["link"], t["source_state"]) for t in rel["transformed"]] == [
        ("LOC-1.1", "source", "current"),
        ("LOC-1.2", "source", "current"),
    ]
    assert out["before"]["text"] == DESCRIPTION
    assert out["before"]["id"] == "LOC-1"
    assert [m["id"] for m in out["after"]["requirements"]] == ["LOC-1.1", "LOC-1.2"]
    assert out["verdict"] == "improved"
    assert out["ears"] == {
        "before": {"compliant": False},
        "after": {"compliant": True, "compliant_count": 2, "total": 2},
    }


def test_the_json_shape(repo):
    ticket(DESCRIPTION, FIRST)
    out = data(run("compare", "LOC-1", "--json"))
    assert list(out) == [
        "success", "evaluator_version", "ruleset_version", "scoring", "relationship", "warnings",
        "before",
        "after", "compared_dimensions", "excluded_dimensions", "score", "dimensions", "issues",
        "ears", "structural", "semantic_equivalence", "verdict",
    ]  # fmt: skip
    assert out["relationship"]["type"] == "one-to-one"
    assert list(out["after"]) == ["aggregation", "score", "dimensions", "critical", "members",
                                  "requirements"]  # fmt: skip
    assert list(out["score"]) == ["before", "after", "delta"]
    assert list(out["issues"]) == ["resolved", "remaining", "introduced"]
    assert list(out["structural"]) == ["information_loss", "additions"]
    assert out["semantic_equivalence"]["status"] == "not_assessed"


def test_the_published_section_is_not_part_of_the_original(repo):
    published = f"{DESCRIPTION}\n\n## Requirements (EARS)\n\n1. {FIRST}\n"
    ticket(published, FIRST)
    out = data(run("compare", "LOC-1", "--json"))
    assert out["before"]["text"] == DESCRIPTION


def test_a_markdown_description_is_read_line_by_line():
    assert prose("# Refunds\n\n- Over 500 EUR need a manager\n- Paid in 2 days\n") == (
        "Refunds. Over 500 EUR need a manager. Paid in 2 days."
    )
    assert prose("One sentence\nthat wraps.") == "One sentence that wraps."
    assert prose("Intro:\n1. first\n   continued\n2) second") == "Intro: first continued. second."
    assert prose("Plain text.") == "Plain text."


def test_a_ticket_with_no_description_uses_its_title(repo):
    run("ticket", "create", "local", "--title", "Refunds must be fast")
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", FIRST)
    out = data(run("compare", "LOC-1", "--json"))
    assert out["before"]["text"] == "Refunds must be fast"


def test_deprecated_requirements_are_left_out(repo):
    ticket(DESCRIPTION, FIRST, SECOND)
    run("deprecate", "LOC-1.2")
    out = data(run("compare", "LOC-1", "--json"))
    assert [t["id"] for t in out["relationship"]["transformed"]] == ["LOC-1.1"]


def test_explicit_requirements_and_texts(repo):
    ticket(DESCRIPTION)
    run("new", "-c", "billing-app", "-f", "refunds", "--text", FIRST)
    out = data(run("compare", "LOC-1", "--to", "bill-001", "--to-text", SECOND, "--json"))
    assert [(t["id"], t["link"]) for t in out["relationship"]["transformed"]] == [
        ("BILL-001", "explicit"),
        ("#1", "text"),
    ]
    out = data(run("compare", "--original", DESCRIPTION, "--to-text", FIRST, "--json"))
    assert out["relationship"]["original"]["kind"] == "text"
    assert out["relationship"]["original"]["id"] is None


def test_nothing_to_compare_with_is_not_found(repo):
    ticket(DESCRIPTION)
    r = run("compare", "LOC-1", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")
    assert "--to" in data(r)["error"]["message"]
    r = run("compare", "LOC-99", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")
    r = run("compare", "LOC-1", "--to", "BILL-404", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")


def test_usage_errors(repo):
    ticket(DESCRIPTION, FIRST)
    for args in (
        ["LOC-1", "--original", DESCRIPTION],
        [],
        ["--original", DESCRIPTION],
        ["--original", " ", "--to-text", FIRST],
        ["--original", DESCRIPTION, "--to-text", ""],
    ):
        r = run("compare", *args, "--json")
        assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage"), args


def test_a_regression_exits_1_as_a_result(repo):
    good = "When a user signs in, the platform shall record the time within 2 seconds."
    worse = good.replace("the time", "the time in a simple way")
    r = run("compare", "--original", good, "--to-text", worse, "--json")
    out = data(r)
    assert r.exit_code == 1 and out["success"] is False and "error" not in out
    assert out["verdict"] == "regressed"


def test_information_loss_does_not_change_the_exit_code(repo):
    r = run("compare", "--original", "The platform must keep 30 days of logs.",
            "--to-text", "The platform shall keep logs.", "--json")  # fmt: skip
    out = data(r)
    assert r.exit_code == 0
    assert [e["rule"] for e in out["structural"]["information_loss"]] == ["lost-number"]


def test_human_output(repo):
    ticket(DESCRIPTION, FIRST, SECOND)
    r = run("compare", "LOC-1")
    assert r.exit_code == 0
    out = r.stdout
    assert "LOC-1 -> LOC-1.1, LOC-1.2  (one-to-many)" in out
    assert "Score" in out and "improved" in out
    assert "ambiguity" in out and "before" in out and "after" in out and "delta" in out
    assert "Resolved" in out and "unmeasurable" in out
    assert "Semantic equivalence: not assessed (human review)" in out
    r = run("compare", "--original", "The platform must keep 30 days of logs.",
            "--to-text", "The platform shall keep logs.")  # fmt: skip
    assert "Information loss" in r.stdout and "lost-number" in r.stdout and "'30'" in r.stdout


def test_a_heading_is_never_joined_to_the_next_line():
    assert prose("## Context\nCustomers complain.\n# Goal\n- Pay fast") == (
        "Context. Customers complain. Goal. Pay fast."
    )
