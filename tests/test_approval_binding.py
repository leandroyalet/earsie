"""Approval is bound to the text that was approved."""

import json
import re

from earsie.core.model import approval_hash
from tests.conftest import publish_yes, run

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."


def data(result):
    return json.loads(result.stdout)


def entry_file(repo):
    return repo / "requirements" / "billing-app" / "refunds.md"


def approved(repo, *extra):
    assert (
        run("new", "-c", "billing-app", "-f", "refunds", *extra, "--text", SENTENCE).exit_code == 0
    )
    rid = "LOC-1.1" if extra else "BILL-001"
    assert run("approve", rid).exit_code == 0
    return rid


def test_the_hash_ignores_spacing_only():
    assert approval_hash("The  app shall\n log it.") == approval_hash("The app shall log it.")
    assert approval_hash("The app shall log it.") != approval_hash("The app shall log them.")
    assert len(approval_hash("x")) == 7


def test_approve_records_the_hash_of_the_text(repo):
    approved(repo)
    text = entry_file(repo).read_text()
    assert f"- status: approved @ {approval_hash(SENTENCE)}\n" in text
    row = data(run("list", "--json"))["groups"][0]["requirements"][0]
    assert row["status"] == "approved"


def test_a_text_changed_after_approval_is_an_error(repo):
    approved(repo)
    path = entry_file(repo)
    path.write_text(path.read_text().replace("500 EUR", "5 EUR"))
    report = data(run("check", "--json"))
    assert report["valid"] is False
    [finding] = report["requirements"][0]["findings"]
    assert finding["rule"] == "approval-changed" and finding["severity"] == "error"
    assert "earsie approve BILL-001" in finding["message"]
    # approving again records the new text
    assert run("approve", "BILL-001").exit_code == 0
    assert data(run("check", "--json"))["valid"] is True


def test_spacing_changes_keep_the_approval(repo):
    approved(repo)
    path = entry_file(repo)
    path.write_text(path.read_text().replace("then the billing app", "then the\nbilling app"))
    assert data(run("check", "--json"))["valid"] is True


def test_an_approval_from_before_hashes_is_still_valid(repo):
    approved(repo)
    path = entry_file(repo)
    text = path.read_text()
    path.write_text(text.replace(f"approved @ {approval_hash(SENTENCE)}", "approved"))
    report = data(run("check", "--json"))
    assert report["valid"] is True
    assert [f["rule"] for f in report["requirements"][0]["findings"]] == ["approval-unrecorded"]
    assert data(run("list", "--json"))["groups"][0]["requirements"][0]["status"] == "approved"


def test_a_malformed_approval_is_a_format_error(repo):
    approved(repo)
    path = entry_file(repo)
    path.write_text(path.read_text().replace(f"@ {approval_hash(SENTENCE)}", "@ nothex"))
    rules = [f["rule"] for f in data(run("check", "--json"))["requirements"][0]["findings"]]
    assert rules == ["format-status"]


def test_deprecate_and_edit_drop_the_hash(repo):
    approved(repo)
    run("edit", "BILL-001", "--text", SENTENCE.replace("500", "600"))
    assert "- status: draft\n" in entry_file(repo).read_text()
    run("approve", "BILL-001")
    run("deprecate", "BILL-001")
    assert "- status: deprecated\n" in entry_file(repo).read_text()


def test_publish_refuses_a_requirement_changed_after_approval(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    approved(repo, "--source", "LOC-1")
    path = entry_file(repo)
    path.write_text(path.read_text().replace("500 EUR", "5 EUR"))
    out = data(run("publish", "LOC-1", "--json"))
    assert out["success"] is False and out["plan"] is None
    assert any("LOC-1.1 changed after it was approved" in b for b in out["blocked"])
    assert "5 EUR" not in run("export", "LOC-1").output
    r = publish_yes("LOC-1")
    assert r.exit_code != 0
    ticket = json.loads((repo / ".earsie" / "tickets" / "LOC-1.json").read_text())
    assert ticket["description"] == "All refunds."


# ---------------------------------------------------------------- scenarios

SCENARIO = """\
@LOC-1.1
Scenario: A large refund waits
  Given an order of 800 EUR
  When the customer asks for a full refund
  Then the refund waits for manager approval
"""


def feature(repo):
    return repo / "requirements" / "billing-app" / "refunds.feature"


def with_scenario(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    approved(repo, "--source", "LOC-1")
    assert run("scenario", "add", "--text", SCENARIO).exit_code == 0
    assert run("approve", str(feature(repo))).exit_code == 0
    return feature(repo)


def scenario_findings(repo):
    report = data(run("check", "--json"))
    return report, [f["rule"] for s in report["scenarios"] for f in s["findings"]]


def test_approving_a_scenario_records_its_hash(repo):
    path = with_scenario(repo)
    text = path.read_text()
    assert "@draft" not in text
    assert re.search(r"^  @LOC-1\.1 @approved-[0-9a-f]{7}$", text, re.M), text
    report, rules = scenario_findings(repo)
    assert report["valid"] is True and rules == []
    assert run("approve", str(path)).exit_code == 0  # again: nothing changes
    assert path.read_text() == text


def test_a_scenario_changed_after_approval_is_an_error_and_not_published(repo):
    path = with_scenario(repo)
    path.write_text(path.read_text().replace("800 EUR", "80 EUR"))
    report, rules = scenario_findings(repo)
    assert report["valid"] is False and rules == ["approval-changed"]
    out = data(run("publish", "LOC-1", "--json"))
    assert "80 EUR" not in out["diff"]
    status = data(run("status", "LOC-1", "--json"))["tickets"][0]
    assert "LOC-1.1" in status["uncovered"]  # a changed scenario covers nothing
    assert run("approve", str(path)).exit_code == 0
    report, rules = scenario_findings(repo)
    assert report["valid"] is True and rules == []
    assert len(re.findall(r"@approved-", path.read_text())) == 1


def test_retagging_a_scenario_to_another_requirement_needs_approval(repo):
    path = with_scenario(repo)
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1",
        "--text", "The billing app shall log each refund.")  # fmt: skip
    path.write_text(path.read_text().replace("@LOC-1.1 ", "@LOC-1.2 "))
    assert scenario_findings(repo)[1] == ["approval-changed"]


def test_a_scenario_with_no_recorded_approval_warns_and_blocks_publish(repo):
    path = with_scenario(repo)
    path.write_text(re.sub(r" @approved-[0-9a-f]+", "", path.read_text()))
    report, rules = scenario_findings(repo)
    assert report["valid"] is True and rules == ["approval-unrecorded"]
    out = data(run("publish", "LOC-1", "--json"))
    assert any("'A large refund waits'" in b and "earsie approve" in b for b in out["blocked"])
    assert run("approve", str(path)).exit_code == 0
    assert data(run("publish", "LOC-1", "--json"))["blocked"] == []


def test_a_requirement_with_no_recorded_approval_warns_and_blocks_publish(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    approved(repo, "--source", "LOC-1")
    path = entry_file(repo)
    path.write_text(re.sub(r"approved @ [0-9a-f]+", "approved", path.read_text()))
    rules = [f["rule"] for f in data(run("check", "--json"))["requirements"][0]["findings"]]
    assert rules == ["approval-unrecorded"]
    out = data(run("publish", "LOC-1", "--json"))
    assert any("LOC-1.1" in b and "earsie approve LOC-1.1" in b for b in out["blocked"])
    run("approve", "LOC-1.1")
    assert data(run("publish", "LOC-1", "--json"))["blocked"] == []


def test_approval_tags_given_to_scenario_add_do_not_approve(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    approved(repo, "--source", "LOC-1")
    forged = SCENARIO.replace("@LOC-1.1", "@LOC-1.1 @approved-0000000")
    assert run("scenario", "add", "--text", forged).exit_code == 0
    text = feature(repo).read_text()
    assert "@approved-" not in text and "@draft" in text


def test_the_unrecorded_warning_can_be_turned_off_but_publish_still_refuses(repo):
    path = with_scenario(repo)
    path.write_text(re.sub(r" @approved-[0-9a-f]+", "", path.read_text()))
    req = entry_file(repo)
    req.write_text(re.sub(r"approved @ [0-9a-f]+", "approved", req.read_text()))
    toml = repo / "earsie.toml"
    toml.write_text(toml.read_text().replace("[rules]\n", '[rules]\napproval-unrecorded = "off"\n'))
    assert data(run("check", "--json"))["summary"]["warnings"] == 0
    assert len(data(run("publish", "LOC-1", "--json"))["blocked"]) == 2


def test_the_approval_goes_above_the_scenario_even_with_tagged_examples(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    approved(repo, "--source", "LOC-1")
    path = feature(repo)
    path.write_text(
        "Feature: Refunds\n\n  @LOC-1.1\n  Scenario Outline: Paid\n    Given an order of <n> EUR\n"
        "    When it is refunded\n    Then it is paid\n\n    @draft\n    Examples:\n"
        "      | n   |\n      | 100 |\n"
    )
    assert run("approve", str(path)).exit_code == 0
    text = path.read_text()
    assert re.search(r"  @LOC-1\.1 @approved-[0-9a-f]{7}\n  Scenario Outline: Paid", text), text
    assert "@draft" not in text and "    Examples:" in text
    assert scenario_findings(repo)[1] == []
