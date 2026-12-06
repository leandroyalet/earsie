"""earsie scenario add / edit: scenarios given as Gherkin, checked, written as drafts."""

import json
import re

import pytest

from tests.conftest import run

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."

LARGE = """\
@BILL-001
Scenario: A large refund waits
  Given an order of 800 EUR
  When the customer asks for a full refund
  Then the refund waits for manager approval
"""

SMALL = """\
@BILL-001 @draft # under the limit
Scenario Outline: A small refund is paid
  Given an order of <amount> EUR
  When the customer asks for a full refund
  Then the refund is paid
    \"\"\"
    Paid: <amount> EUR
    \"\"\"

  Examples:
    | amount |
    | 100    |
"""


@pytest.fixture
def refunds(repo):
    r = run("new", "-c", "billing-app", "-f", "refunds", "--text", SENTENCE)
    assert r.exit_code == 0, r.output
    return repo / "requirements" / "billing-app" / "refunds.feature"


def add(text, *extra):
    return run("scenario", "add", "--text", text, *extra)


def data(result):
    return json.loads(result.stdout)


# ---------------------------------------------------------------- add


def test_add_creates_the_feature_file_beside_the_requirements(refunds):
    r = add(LARGE + "\n" + SMALL, "--json")
    out = data(r)
    assert r.exit_code == 0, r.stdout
    assert (out["written"], out["created_file"], out["file"]) == (
        True, True, "requirements/billing-app/refunds.feature",
    )  # fmt: skip
    assert [(s["name"], s["line"], s["draft"]) for s in out["scenarios"]] == [
        ("A large refund waits", 4, True), ("A small refund is paid", 10, True),
    ]  # fmt: skip
    text = refunds.read_text()
    assert text.startswith("Feature: Refunds\n\n  @BILL-001 @draft\n  Scenario: A large refund")
    assert "  @BILL-001 @draft # under the limit\n" in text  # @draft once, comment kept
    assert '      """\n      Paid: <amount> EUR\n      """\n' in text  # doc string kept
    assert run("check").exit_code == 0


def test_add_appends_and_keeps_the_file_as_it_is(refunds):
    refunds.write_bytes(
        b"Feature: Refunds\r\n# kept\r\n\r\n    @BILL-001\r\n    Scenario: First\r\n"
        b"      Given an order\r\n      When it is refunded\r\n      Then it is paid\r\n\r\n\r\n"
    )
    before = refunds.read_bytes().rstrip(b"\r\n")
    assert add(LARGE).exit_code == 0
    after = refunds.read_bytes()
    assert after.startswith(before + b"\r\n\r\n    @BILL-001 @draft\r\n    Scenario: A large")
    assert b"\n" not in after.replace(b"\r\n", b"")  # still CRLF
    assert run("check").exit_code == 0


@pytest.mark.parametrize(
    "text, rule",
    [
        ("Scenario: No tag\n  Given a\n  When b\n  Then c\n", "gherkin-untraced"),
        ("@BILL-009\nScenario: Unknown\n  Given a\n  When b\n  Then c\n",
         "gherkin-unknown-requirement"),
        ("@BILL-001\nScenario: No then\n  Given a\n  When b\n", "gherkin-no-then"),
        (LARGE + LARGE, "gherkin-duplicate-name"),
        ("Feature: Refunds\n" + LARGE, "gherkin-structure"),
        ("Background:\n  Given a\n" + LARGE, "gherkin-structure"),
        ("", "gherkin-empty"),
    ],
)  # fmt: skip
def test_add_writes_nothing_when_anything_has_an_error(refunds, text, rule):
    r = add(text, "--json")
    out = data(r)
    assert r.exit_code == 1 and out["success"] is False and out["written"] is False
    rules = [p["rule"] for p in out["problems"]]
    rules += [f["rule"] for s in out["scenarios"] for f in s["findings"]]
    assert rule in rules
    assert not refunds.exists()


def test_add_refuses_a_deprecated_requirement_and_a_name_already_taken(refunds):
    assert add(LARGE).exit_code == 0
    before = refunds.read_text()
    out = data(add(LARGE, "--json"))
    assert out["scenarios"][0]["findings"][0]["message"] == (
        "requirements/billing-app/refunds.feature already has a scenario named "
        "'A large refund waits'."
    )
    run("deprecate", "BILL-001")
    out = data(add(LARGE.replace("waits", "is held"), "--json"))
    assert out["scenarios"][0]["findings"][0]["rule"] == "gherkin-deprecated-requirement"
    assert refunds.read_text() == before


def test_add_refuses_scenarios_for_two_features_and_a_broken_file(refunds):
    run("new", "-c", "billing-app", "-f", "audit", "--response", "log each refund")
    other = LARGE.replace("@BILL-001", "@BILL-002").replace("waits", "is logged")
    r = add(LARGE + "\n" + other)
    assert r.exit_code == 1 and "several features" in r.stderr

    refunds.write_text('Feature: Refunds\n\n  @BILL-001\n  Scenario: Open\n    Given a\n    """\n')
    out = data(add(LARGE, "--json"))
    assert out["problems"][0]["rule"] == "gherkin-file"
    assert "A large refund" not in refunds.read_text()


def test_add_needs_text_or_input(refunds, tmp_path):
    r = run("scenario", "add", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage")
    source = tmp_path / "in.feature"
    source.write_text(LARGE)
    assert run("scenario", "add", "--input", str(source)).exit_code == 0
    assert run("scenario", "add", "--input", "-", input=SMALL).exit_code == 0
    assert refunds.read_text().count("@draft") == 2


# ---------------------------------------------------------------- edit


def edit(name, text, *extra, path="requirements/billing-app/refunds.feature"):
    return run("scenario", "edit", path, name, "--text", text, *extra)


def test_edit_replaces_one_scenario_and_keeps_the_rest(refunds):
    assert add(LARGE + "\n" + SMALL).exit_code == 0
    text = refunds.read_text().replace(
        "manager approval\n", "manager approval\n  # a note after the scenario\n", 1
    )
    refunds.write_text(text)
    new = LARGE.replace("800 EUR", "900 EUR")
    r = edit("A large refund waits", new, "--json")
    out = data(r)
    assert r.exit_code == 0 and out["written"] is True
    assert refunds.read_text() == text.replace("800 EUR", "900 EUR")


def test_editing_an_approved_scenario_makes_it_a_draft_again(refunds):
    assert add(LARGE + "\n" + SMALL).exit_code == 0
    assert run("approve", str(refunds)).exit_code == 0

    out = data(edit("A large refund waits", LARGE, "--json"))  # the same text
    assert out["written"] is False
    assert "@draft" not in refunds.read_text()

    out = data(edit("A large refund waits", LARGE.replace("800", "900"), "--json"))
    assert (out["status_before"], out["written"]) == ("approved", True)
    text = refunds.read_text()
    assert text.count("@draft") == 1
    assert re.search(
        r"^  @BILL-001 @approved-[0-9a-f]{7} # under the limit$", text, re.M
    )  # still approved


def test_edit_stops_before_a_rule_and_keeps_its_indentation(refunds):
    refunds.write_text(
        "Feature: Refunds\n\n  Rule: Limits\n\n    @BILL-001\n    Scenario: First\n"
        "      Given a\n      When b\n      Then c\n\n  @ops\n  Rule: Other\n\n"
        "    @BILL-001\n    Scenario: Second\n      Given a\n      When b\n      Then c\n"
    )
    new = "@BILL-001\nScenario: First\n  Given a\n  When b\n  Then d\n"
    assert edit("First", new).exit_code == 0
    text = refunds.read_text()
    assert "    @BILL-001 @draft\n    Scenario: First\n      Given a\n" in text
    assert "      Then d\n\n  @ops\n  Rule: Other\n" in text
    assert run("check").exit_code == 0


def test_edit_refusals(refunds, repo):
    assert add(LARGE + "\n" + SMALL).exit_code == 0
    before = refunds.read_text()

    r = edit("A large refund waits", LARGE + "\n" + SMALL.replace("small", "tiny"))
    assert r.exit_code == 1 and "Give one scenario" in r.stderr
    out = data(edit("A large refund waits", SMALL, "--json"))  # the other one's name
    assert out["scenarios"][0]["findings"][-1]["rule"] == "gherkin-duplicate-name"
    assert refunds.read_text() == before

    r = edit("Nope", LARGE, "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")
    (repo / "elsewhere.feature").write_text("Feature: X\n")
    r = edit("X", LARGE, "--json", path="elsewhere.feature")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")


# ---------------------------------------------------------------- remove


def remove(name, *extra, path="requirements/billing-app/refunds.feature"):
    return run("scenario", "remove", path, name, *extra)


def test_remove_takes_out_one_scenario_and_keeps_the_rest(refunds):
    assert add(LARGE + "\n" + SMALL).exit_code == 0
    before = refunds.read_text()
    r = remove("A large refund waits", "--json")
    out = data(r)
    assert r.exit_code == 0, r.stdout
    assert (out["removed"], out["name"], out["status_before"]) == (
        True, "A large refund waits", "draft",
    )  # fmt: skip
    text = refunds.read_text()
    assert "A large refund waits" not in text and "A small refund is paid" in text
    assert text.startswith("Feature: Refunds\n\n  @BILL-001 @draft # under the limit\n")
    assert "\n\n\n" not in text
    start, end = before.index("  @BILL-001 @draft\n"), before.index("  @BILL-001 @draft # under")
    assert text == before[:start] + before[end:]
    assert run("check").exit_code == 0


def test_remove_refusals(refunds):
    assert add(LARGE + "\n" + LARGE.replace("waits", "is held")).exit_code == 0
    r = remove("Nope", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")
    text = refunds.read_text()
    refunds.write_text(text.replace("is held", "waits"))  # two scenarios with one name
    r = remove("A large refund waits", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (1, "refused")
    assert "several scenarios named" in data(r)["error"]["message"]
    assert refunds.read_text() == text.replace("is held", "waits")


def test_the_summary_counts_one_scenario_in_the_singular(refunds):
    assert add(LARGE).exit_code == 0
    assert "1 requirement, 1 scenario checked: 0 errors" in run("check").stdout
