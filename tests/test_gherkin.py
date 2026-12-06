import json
import re

import pytest

from earsie.core.gherkin import parse
from tests.conftest import run
from tests.test_policies import with_policies

GOOD = """\
# A comment
@billing
Feature: Refunds
  Free text describing the feature.

  Background:
    Given a signed-in customer

  @ENG-12.1 @draft
  Scenario: Large refund needs a manager
    Some description of the scenario.
    Given an order of 800 EUR
    When the customer asks for a full refund
    Then the refund waits for manager approval
    And the customer sees "pending approval"

  @ENG-12.2
  Scenario Outline: Refunds are logged
    Given an order of <amount> EUR
    When a refund of <amount> EUR is made
    Then the log has an entry with:
      | field  | value    |
      | amount | <amount> |
    And the receipt reads:
      \"\"\"
      # Not a comment
      Refund: <amount> EUR
      \"\"\"

    Examples:
      | amount |
      | 10     |
      | 900    |
"""


def rules(text):
    ff = parse(text)
    return [f.rule for _, f in ff.problems] + [f.rule for s in ff.scenarios for f in s.findings]


def test_a_well_formed_file():
    ff = parse(GOOD)
    assert rules(GOOD) == []
    assert ff.name == "Refunds"
    first, second = ff.scenarios
    assert first.tags == ["@billing", "@ENG-12.1", "@draft"] and first.draft
    assert first.requirement_ids == ["ENG-12.1"] and first.tag_lines == [9]
    assert [s.keyword for s in first.steps] == ["Given", "When", "Then", "And"]
    assert second.outline and second.examples == [["amount"]] and not second.draft
    assert first.text().startswith("Scenario: Large refund needs a manager\n  Given an order")
    assert "# Not a comment" in second.text() and "# A comment" not in second.text()
    assert ff.background_text() == "Background:\n  Given a signed-in customer"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Scenario: x\n  Given a\n  When b\n", ["gherkin-no-then"]),
        ("Scenario: x\n", ["gherkin-empty"]),
        ("Scenario: x\n  When b\n  Given a\n  Then c\n", ["gherkin-step-order"]),
        ("Scenario: x\n  And a\n  Then c\n", ["gherkin-step-order"]),
        (
            "Scenario: x\n  Given a\n  When b\n  Then c\n  When d\n  Then e\n",
            ["gherkin-multiple-cycles"],
        ),
        ("Scenario Outline: x\n  Given <a>\n  Then b\n", ["gherkin-outline"]),
        (
            "Scenario Outline: x\n  Given <a> and <b>\n  Then c\n"
            "  Examples:\n    | a |\n    | 1 |\n",
            ["gherkin-outline"],
        ),
        ("Scenario: x\n  Given a\n    | a | b |\n    | 1 |\n  Then c\n", ["gherkin-table"]),
        ("Scenario: x\n  Given a\n  Examples:\n  Then c\n", ["gherkin-structure"]),
        ("Scenario: x\n  Given a\n  this is not a step\n  Then c\n", ["gherkin-structure"]),
        ("  Given a\n", ["gherkin-structure"]),
        ('Scenario: x\n  Given a\n  Then b\n    """\n    never closed\n', ["gherkin-structure"]),
        ("Scenario: x\n  Given a\n  Then c\n@orphan\n", ["gherkin-structure"]),
        ("Scenario: x\n  * a\n  Then c\n", []),
        ("Scenario: x\n  Given a\n  * b\n  Then c\n  * d\n", []),
    ],
)
def test_structure_rules(body, expected):
    text = "Feature: F\n" + body
    assert rules(text) == expected


def test_language_and_missing_feature():
    assert rules("# language: es\nFeature: F\n") == ["gherkin-language"]
    assert rules("Scenario: x\n  Given a\n  Then b\n")[0] == "gherkin-structure"
    assert rules("") == ["gherkin-structure"]


def feature(repo, text, name="refunds"):
    path = repo / "requirements" / "billing-app" / f"{name}.feature"
    path.write_text(text)
    return path


def setup_ticket(repo):
    from tests.test_sources import ISSUE, SENTENCE, add, imp

    imp(ISSUE | {"labels": {"nodes": [{"name": "acceptance"}]}})
    add("--text", SENTENCE)
    add("--response", "log each refund")
    run("approve", "ENG-12.1", "ENG-12.2")


def test_check_traces_tags_and_reports_scenarios(repo):
    setup_ticket(repo)
    feature(
        repo,
        "Feature: Refunds\n"
        "  @ENG-12.1\n  Scenario: ok\n    Given a\n    Then b\n"
        "  @ENG-99.1\n  Scenario: unknown\n    Given a\n    Then b\n"
        "  Scenario: untraced\n    Given a\n    Then b\n"
        "  @ENG-12.2\n  Scenario: no then\n    Given a\n",
    )
    run("deprecate", "ENG-12.2")
    r = run("check", "--json")
    assert r.exit_code == 1
    data = json.loads(r.output)
    found = {s["name"]: [f["rule"] for f in s["findings"]] for s in data["scenarios"]}
    unrecorded = "approval-unrecorded"  # written by hand with no @draft and no record
    assert found == {
        "ok": [unrecorded],
        "unknown": ["gherkin-unknown-requirement", unrecorded],
        "untraced": ["gherkin-untraced", unrecorded],
        "no then": ["gherkin-no-then", "gherkin-deprecated-requirement", unrecorded],
    }
    text = run("check").output
    assert "requirements/billing-app/refunds.feature:7  Scenario: unknown" in text
    assert "scenarios checked" in text
    # a path filter also applies to feature files
    data = json.loads(run("check", "requirements/platform", "--json").output)
    assert data["scenarios"] == []


def test_gherkin_warning_severity_is_configurable(repo):
    feature(repo, "Feature: F\n  @draft\n  Scenario: untraced\n    Given a\n    Then b\n")
    toml = (repo / "earsie.toml").read_text()
    (repo / "earsie.toml").write_text(
        toml.replace("[rules]\n", '[rules]\ngherkin-untraced = "off"\n')
    )
    assert json.loads(run("check", "--json").output)["summary"]["warnings"] == 0


def test_approve_scenarios_and_coverage(repo):
    with_policies(repo)
    setup_ticket(repo)
    status = json.loads(run("status", "ENG-12", "--json").output)["tickets"][0]
    assert status["policy"]["name"] == "story" and status["uncovered"] == ["ENG-12.1", "ENG-12.2"]

    path = feature(
        repo,
        "Feature: Refunds\n"
        "  @ENG-12.1 @draft\n  Scenario: manager\n    Given a\n    Then b\n"
        "  @draft\n  @ENG-12.2\n  Scenario: log\n    Given a\n    Then b\n"
        "  @draft @ENG-99.9\n  Scenario: broken\n    Given a\n    Then b\n",
    )
    r = run("approve", str(path), "--scenario", "manager", "--scenario", "nope")
    assert r.exit_code == 1
    assert "'manager' draft -> approved" in r.output and "no scenario named 'nope'" in r.output
    assert re.search(r"  @ENG-12\.1 @approved-[0-9a-f]{7}\n  Scenario: manager", path.read_text())

    status = json.loads(run("status", "ENG-12", "--json").output)["tickets"][0]
    assert status["covered"] == ["ENG-12.1"] and status["uncovered"] == ["ENG-12.2"]

    r = run("approve", str(path))
    assert r.exit_code == 1 and "'broken' not approved, it has errors" in r.output
    assert "'log' draft -> approved" in r.output
    text = path.read_text()
    assert (
        re.search(r"  @ENG-12\.2 @approved-[0-9a-f]{7}\n  Scenario: log", text)
        and "@draft @ENG-99.9" in text
    )
    assert json.loads(run("status", "ENG-12", "--json").output)["tickets"][0]["complete"]

    out = run("trace", "ENG-12.1").output
    assert "scenario  manager  requirements/billing-app/refunds.feature:3" in out
    assert run("approve", "ENG-12.1", "--scenario", "x").exit_code == 2


def test_approve_whole_file_removes_inherited_draft_and_refuses_files_with_errors(repo):
    setup_ticket(repo)
    path = feature(
        repo,
        "@draft\nFeature: Refunds\n  @ENG-12.1\n  Scenario: a\n    Given a\n    Then b\n",
    )
    r = run("approve", str(path), "--scenario", "a")
    assert "inherits @draft" in r.output
    assert "'a' draft -> approved" in run("approve", str(path)).output
    assert path.read_text().startswith("Feature: Refunds\n")
    assert "no draft scenarios" in run("approve", str(path)).output

    bad = feature(repo, "Feature: X\n  Given a\n", name="bad")
    assert "the file has errors" in run("approve", str(bad)).output
    assert run("approve", "missing.feature").exit_code == 1


def test_export_publishes_approved_scenarios_per_policy(repo):
    with_policies(repo)
    setup_ticket(repo)
    feature(
        repo,
        "Feature: Refunds\n  Background:\n    Given a signed-in customer\n"
        "  # internal note\n  @ENG-12.1\n  Scenario: manager\n    Given an order of 800 EUR\n"
        "    Then the refund waits for approval\n"
        "  @ENG-12.2 @draft\n  Scenario: draft one\n    Given a\n    Then b\n",
    )
    section = run("export", "ENG-12").output
    assert section.endswith(
        "## Acceptance criteria (Gherkin)\n\n```gherkin\n"
        "Background:\n  Given a signed-in customer\n\n"
        "Scenario: manager\n  Given an order of 800 EUR\n  Then the refund waits for approval\n"
        "```\n"
    )
    assert "draft one" not in section and "internal note" not in section and "@ENG" not in section

    full = run("export", "ENG-12", "--description").output
    from tests.test_sources import ISSUE, imp

    r = imp(ISSUE | {"description": full, "labels": {"nodes": [{"name": "acceptance"}]}})
    assert "ENG-12  unchanged" in r.output

    # a policy with gherkin = "none" publishes requirements only
    toml = (repo / "earsie.toml").read_text()
    (repo / "earsie.toml").write_text(toml + '\n[tickets."ENG-12"]\npolicy = "none"\n')
    toml = (repo / "earsie.toml").read_text().replace('[tickets."LOC-4"]\npolicy = "story"\n', "")
    (repo / "earsie.toml").write_text(toml)
    assert "Gherkin" not in run("export", "ENG-12").output
