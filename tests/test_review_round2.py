"""Regressions found by the review of the safety and approval changes."""

import json
import tempfile

from earsie.storage import files
from tests.conftest import run

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."
STEPS = "    Given an order of 800 EUR\n    When a full refund is asked\n    Then it waits\n"


def data(result):
    return json.loads(result.stdout)


def feature(repo):
    return repo / "requirements" / "billing-app" / "refunds.feature"


def ticket_with_requirement(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", SENTENCE)
    assert run("approve", "LOC-1.1").exit_code == 0


def approved_feature(repo, text):
    ticket_with_requirement(repo)
    path = feature(repo)
    path.write_text(text)
    assert run("approve", str(path)).exit_code == 0, run("check").stdout
    return path


def rules(repo):
    report = data(run("check", "--json"))
    return [f["rule"] for s in report["scenarios"] for f in s["findings"]]


# 1 -------------------------------------------------------------------------


def test_a_changed_background_needs_the_scenarios_approved_again(repo):
    path = approved_feature(
        repo,
        "Feature: Refunds\n\n  Background:\n    Given a manager is on duty\n\n"
        f"  @LOC-1.1 @draft\n  Scenario: Waits\n{STEPS}",
    )
    assert rules(repo) == []
    path.write_text(path.read_text().replace("is on duty", "is away"))
    assert rules(repo) == ["approval-changed"]
    out = data(run("publish", "LOC-1", "--json"))
    assert out["plan"] is None and "is away" not in out["diff"]


# 2 and 8 -------------------------------------------------------------------


def test_publish_refuses_a_scenario_changed_after_approval(repo):
    path = approved_feature(
        repo, f"Feature: Refunds\n\n  @LOC-1.1 @draft\n  Scenario: Waits\n{STEPS}"
    )
    plan = data(run("publish", "LOC-1", "--json"))["plan"]
    assert run("publish", "LOC-1", "--yes", "--plan", plan).exit_code == 0
    path.write_text(path.read_text().replace("it waits", "it waits a day"))
    out = data(run("publish", "LOC-1", "--json"))
    assert out["success"] is False and out["plan"] is None
    assert any("'Waits'" in b and "changed after it was approved" in b for b in out["blocked"])
    assert out["diff"] == ""  # a blocked plan deletes nothing, not even in its preview


# 3 and 4 -------------------------------------------------------------------

FIRST = "The platform shall hash each password."
SECOND = "The platform shall log each sign-in."


def login(repo, text):
    for sentence in (FIRST, SECOND):
        run("new", "-c", "platform", "-f", "login", "--text", sentence)
    path = repo / "requirements" / "platform" / "login.feature"
    path.write_text(text)
    return path


def moved(repo, target_text=None):
    if target_text is not None:
        (repo / "requirements" / "platform" / "audit.feature").write_text(target_text)
    out = data(run("move", "PLAT-002", "-c", "platform", "-f", "audit", "--json"))
    return out["requirements"][0]


SCENARIO = (
    "  @PLAT-002\n  Scenario: Logged\n"
    "    Given a user\n    When they sign in\n    Then it is logged\n"
)


def test_move_keeps_scenarios_that_inherit_tags_from_the_feature_line(repo):
    origin = login(repo, "@draft\nFeature: Login\n\n" + SCENARIO)
    before = origin.read_text()
    row = moved(repo)
    assert row["scenarios"] == []
    assert any("tags on its Feature line" in k for k in row["scenarios_kept"])
    assert origin.read_text() == before


def test_move_does_not_put_scenarios_into_a_target_with_a_background_rule_or_errors(repo):
    for target in (
        "Feature: Audit\n\n  Background:\n    Given the mail server is down\n",
        "Feature: Audit\n\n  Rule: Resets\n",
        'Feature: Audit\n\n  @draft\n  Scenario: Other\n    Given x\n    """\n',
    ):
        origin = login(repo, "Feature: Login\n\n" + SCENARIO)
        row = moved(repo, target)
        assert row["scenarios"] == [], target
        assert any("audit.feature" in k for k in row["scenarios_kept"]), row
        assert "Logged" in origin.read_text()
        run("move", "PLAT-002", "-c", "platform", "-f", "login")  # back, for the next target


# 5 -------------------------------------------------------------------------


def test_ticket_key_tags_do_not_change_the_approval(repo):
    path = approved_feature(
        repo, f"Feature: Refunds\n\n  @LOC-1.1 @draft\n  Scenario: Waits\n{STEPS}"
    )
    path.write_text(path.read_text().replace("  @LOC-1.1 ", "  @LOC-1 @smoke @LOC-1.1 "))
    path.write_text("@ENG-9\n" + path.read_text())
    assert rules(repo) == []


# 6 -------------------------------------------------------------------------


def test_scenario_add_marks_a_draft_whose_tags_are_only_on_its_examples(repo):
    ticket_with_requirement(repo)
    text = (
        "Scenario Outline: Refund of <n>\n  Given an order of <n> EUR\n  When it is refunded\n"
        "  Then it waits\n\n  @LOC-1.1\n  Examples:\n    | n   |\n    | 800 |\n"
    )
    assert run("scenario", "add", "--text", text).exit_code == 0
    report = data(run("check", "--json"))
    assert [s["draft"] for s in report["scenarios"]] == [True]
    assert "@draft" in feature(repo).read_text()


# 7 -------------------------------------------------------------------------


def test_trace_approve_and_deprecate_accept_any_case(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", SENTENCE)
    assert run("trace", "loc-1").exit_code == 0
    assert run("trace", "loc-1.1").exit_code == 0
    assert run("approve", "loc-1.1").exit_code == 0
    assert run("deprecate", "loc-1.1").exit_code == 0
    assert "- status: deprecated" in (repo / "requirements/billing-app/refunds.md").read_text()


# the lock --------------------------------------------------------------------


def test_the_lock_is_the_same_whatever_the_temp_directory(repo, monkeypatch, tmp_path):
    (repo / ".git").mkdir()
    paths = set()
    for tmp in ("a", "b"):
        (tmp_path / tmp).mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / tmp))
        paths.add(files.lock_path(repo))
    assert paths == {repo / ".git" / "earsie.lock"}


def test_without_git_the_lock_is_in_the_earsie_folder(repo):
    assert files.lock_path(repo) == repo / ".earsie" / "earsie.lock"


def test_in_a_git_worktree_the_lock_is_in_its_git_folder(repo, tmp_path):
    gitdir = tmp_path / "main" / ".git" / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    (repo / ".git").write_text(f"gitdir: {gitdir}\n")
    assert files.lock_path(repo) == gitdir / "earsie.lock"


# a Rule's Background --------------------------------------------------------

RULES = """\
Feature: Refunds

  Background:
    Given a shop

  Rule: Large refunds

    Background:
      Given a manager is on duty

    @LOC-1.1 @draft
    Scenario: Waits
      Given an order of 800 EUR
      When a full refund is asked
      Then it waits

  Rule: Small refunds

    @LOC-1.1 @draft
    Scenario: Paid
      Given an order of 10 EUR
      When a full refund is asked
      Then it is paid
"""


def test_a_rules_background_belongs_to_its_scenarios_only(repo):
    from earsie.core.gherkin import parse

    waits, paid = parse(RULES).scenarios
    assert "a shop" in waits.background and "manager is on duty" in waits.rule_background
    assert "a shop" in paid.background and paid.rule_background == ""

    approved_feature(repo, RULES)
    out = run("export", "LOC-1").stdout
    section = out[out.index("Acceptance criteria") :]
    assert section.index("manager is on duty") < section.index("Scenario: Waits")
    assert "manager" not in section[section.index("Scenario: Waits") :]
    assert section.count("Given a shop") == 1


# second pass ------------------------------------------------------------------


def test_readme_cannot_be_a_feature_name(repo):
    for args in (["new", "-c", "platform", "-f", "README", "--text", FIRST],
                 ["move", "PLAT-001", "-c", "platform", "-f", "readme"]):  # fmt: skip
        run("new", "-c", "platform", "-f", "login", "--text", FIRST)
        r = run(*args, "--json")
        assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage"), args
        assert "readme" in data(r)["error"]["message"].lower()
    assert not (repo / "requirements" / "platform" / "readme.md").exists()


def test_move_does_not_put_scenarios_under_a_targets_feature_tags(repo):
    origin = login(repo, "Feature: Login\n\n" + SCENARIO)
    row = moved(repo, "@PLAT-001\nFeature: Audit\n")
    assert row["scenarios"] == []
    assert any("tags on its Feature line" in k and "audit.feature" in k
               for k in row["scenarios_kept"])  # fmt: skip
    assert "Logged" in origin.read_text()


def test_published_scenarios_keep_their_rules(repo):
    approved_feature(repo, RULES)
    out = run("export", "LOC-1").stdout
    section = out[out.index("Acceptance criteria") :]
    order = [section.index(s) for s in (
        "Given a shop", "Rule: Large refunds", "manager is on duty", "Scenario: Waits",
        "Rule: Small refunds", "Scenario: Paid",
    )]  # fmt: skip
    assert order == sorted(order)


def test_export_names_the_file_to_approve_for_a_changed_scenario(repo):
    path = approved_feature(
        repo, f"Feature: Refunds\n\n  @LOC-1.1 @draft\n  Scenario: Waits\n{STEPS}"
    )
    path.write_text(path.read_text().replace("it waits", "it waits a day"))
    r = run("export", "LOC-1")
    assert "earsie approve requirements/billing-app/refunds.feature" in r.stderr


def test_renaming_its_rule_needs_the_scenario_approved_again(repo):
    path = approved_feature(repo, RULES)
    assert rules(repo) == []
    path.write_text(path.read_text().replace("Rule: Small refunds", "Rule: Tiny refunds"))
    assert rules(repo) == ["approval-changed"]
