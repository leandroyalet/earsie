import json
import re

import pytest

from tests.conftest import publish_yes, run, workspace_root
from tests.fake_linear import FakeLinear
from tests.test_policies import with_policies

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."


@pytest.fixture
def linear(repo, monkeypatch):
    return FakeLinear(monkeypatch)


def approved_requirement(linear, description="Refunds over 500 EUR need a manager.\n", **kw):
    linear.add("ENG-12", "Refund approval", description, **kw)
    assert run("fetch", "ENG-12").exit_code == 0
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "ENG-12", "--text", SENTENCE)
    run("approve", "ENG-12.1")


def test_projects_lists_teams_and_projects_across_pages(linear):
    linear.teams.append({"id": "team-ops", "key": "OPS", "name": "Operations"})
    linear.teams.append({"id": "team-ux", "key": "UX", "name": "Design"})
    data = json.loads(run("projects", "linear", "--json").output)
    names = [(p["kind"], p["name"]) for p in data["projects"]]
    assert names == [
        ("team", "Engineering"), ("team", "Operations"), ("team", "Design"),
        ("project", "Project 0"), ("project", "Project 1"), ("project", "Project 2"),
    ]  # fmt: skip
    assert "ENG         team      Engineering" in run("projects", "linear").output


def test_create_with_parent_and_labels(linear):
    linear.add("ENG-10", "Refunds")
    run("fetch", "ENG-10")
    r = run("ticket", "create", "linear", "--title", "Manager approval",
            "--description", "Large refunds.", "--parent", "ENG-10",
            "--label", "Acceptance", "--yes")  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "Created ENG-11  Manager approval  https://linear.app/x/issue/ENG-11" in r.output
    inp = linear.mutations()[0]["variables"]["input"]
    assert inp == {
        "teamId": "team-eng",  # taken from the parent's key
        "title": "Manager approval",
        "description": "Large refunds.",
        "parentId": "uuid-ENG-10",
        "labelIds": ["lab-acc"],
    }
    parent = json.loads((workspace_root() / "sources" / "linear" / "ENG-10.json").read_text())
    assert parent["children"] == ["ENG-11"]  # the parent's snapshot was refreshed


def test_create_needs_a_team_and_known_labels(linear):
    r = run("ticket", "create", "linear", "--title", "X", "--yes")
    assert r.exit_code == 2 and "needs a team" in r.output
    r = run(
        "ticket", "create", "linear", "--title", "X", "--team", "ENG", "--label", "ops", "--yes"
    )
    assert r.exit_code == 3 and "no label ops for team ENG" in r.output
    r = run("ticket", "create", "linear", "--title", "X", "--team", "NOPE", "--yes")
    assert r.exit_code == 3 and "no Linear team" in r.output
    assert linear.mutations() == []


def test_link_respects_an_existing_parent(linear):
    linear.add("ENG-1")
    linear.add("ENG-2")
    linear.add("ENG-3", parent="ENG-1")
    assert "Would make ENG-3" in run("ticket", "link", "ENG-3", "--parent", "ENG-2").output
    r = run("ticket", "link", "ENG-3", "--parent", "ENG-2", "--yes")
    assert r.exit_code == 1 and "already has the parent ENG-1" in r.output
    r = run("ticket", "link", "ENG-3", "--parent", "ENG-2", "--replace", "--yes")
    assert r.exit_code == 0, r.output
    assert linear.issues["ENG-3"]["parent"] == {"identifier": "ENG-2"}
    assert len(linear.mutations()) == 1


def test_publish_dry_run_then_write_only_the_managed_section(linear):
    approved_requirement(linear, "Intro.\n\n## Notes\n\nKeep *this*.\n")
    r = run("publish", "ENG-12")
    assert r.exit_code == 0, r.output
    assert "+## Requirements (EARS)" in r.output and "Nothing written" in r.output
    assert linear.mutations() == []

    r = publish_yes("ENG-12")
    assert r.exit_code == 0, r.output
    assert "Updated ENG-12 in linear." in r.output
    assert linear.issues["ENG-12"]["description"] == (
        f"Intro.\n\n## Notes\n\nKeep *this*.\n\n## Requirements (EARS)\n\n1. {SENTENCE}\n"
    )
    assert json.loads(run("check", "--json").output)["summary"]["warnings"] == 0
    r = publish_yes("ENG-12")
    assert "already shows these requirements" in r.output
    assert len(linear.mutations()) == 1


def test_publish_is_blocked_when_something_needs_review(linear):
    linear.add("ENG-12", "Refund approval", "Old text.\n")
    run("fetch", "ENG-12")
    r = run("publish", "ENG-12")
    assert r.exit_code == 1 and "no approved requirements" in r.output

    run("new", "-c", "billing-app", "-f", "refunds", "--source", "ENG-12", "--text", SENTENCE)
    run("approve", "ENG-12.1")
    linear.issues["ENG-12"]["description"] = "New text.\n"
    r = publish_yes("ENG-12")
    assert r.exit_code == 1 and "changed after ENG-12.1 were written" in r.output
    assert "[source changed]" in run("list").output  # the publish stored the new version
    run("trace", "ENG-12.1", "--reviewed")
    assert publish_yes("ENG-12").exit_code == 0
    assert linear.issues["ENG-12"]["description"].startswith("New text.\n\n## Requirements")


def test_publish_follows_the_policy(linear):
    with_policies(workspace_root())
    approved_requirement(linear, labels=["acceptance"])
    r = publish_yes("ENG-12")
    assert r.exit_code == 1 and "requires Gherkin scenarios" in r.output
    assert "--allow-incomplete" in r.output and linear.mutations() == []
    assert publish_yes("ENG-12", "--allow-incomplete").exit_code == 0


def test_publish_stops_if_the_ticket_changes_meanwhile(linear):
    approved_requirement(linear)
    gets = []

    def someone_edits(issue):
        gets.append(1)
        if len(gets) == 2:  # between the plan and the write
            issue["updatedAt"] = "2026-12-02T00:00:00Z"

    plan = json.loads(run("publish", "ENG-12", "--json").stdout)["plan"]
    linear.after_get = someone_edits
    r = run("publish", "ENG-12", "--yes", "--plan", plan)
    assert r.exit_code == 1 and "changed while publishing" in r.output
    assert linear.mutations() == []


def test_publish_warns_when_linear_reformats_the_section(linear):
    approved_requirement(linear)
    linear.on_update = lambda text: text.replace("1. ", "1\\. ")
    r = publish_yes("ENG-12")
    assert r.exit_code == 0
    assert "changed the formatting of the published sections" in r.output
    assert "rest of the description" not in r.output


def test_publish_after_linear_aligns_the_numbers_has_nothing_more_to_write(linear):
    # Linear saves a list of ten or more items with its numbers right-aligned (" 1." ... "10.").
    approved_requirement(linear)
    for n in range(2, 11):
        text = SENTENCE.replace("500 EUR", f"{n}00 EUR")
        run("new", "-c", "billing-app", "-f", "refunds", "--source", "ENG-12", "--text", text)
        run("approve", f"ENG-12.{n}")
    linear.on_update = lambda text: re.sub(r"(?m)^(\d)\. ", r" \1. ", text)
    r = publish_yes("ENG-12")
    assert r.exit_code == 0, r.output
    description = linear.issues["ENG-12"]["description"]
    assert " 1. If a refund" in description and "10. If a refund" in description
    assert "changed the formatting" not in r.output  # the same list, in valid Markdown
    r = run("publish", "ENG-12")
    assert r.exit_code == 0, r.output
    assert "already shows these requirements" in r.output
    assert len(linear.mutations()) == 1


def test_publish_after_linear_escapes_the_numbers_has_nothing_more_to_write(linear):
    approved_requirement(linear)
    linear.on_update = lambda text: text.replace("1. ", "1\\. ")
    publish_yes("ENG-12")
    r = run("publish", "ENG-12", "--json")
    data = json.loads(r.output)
    assert data["unchanged"] is True and data["plan"] is None, data
    assert len(linear.mutations()) == 1


def test_publish_json(linear):
    approved_requirement(linear)
    data = json.loads(run("publish", "ENG-12", "--json").output)
    assert data["requirements"] == ["ENG-12.1"] and data["blocked"] == []
    assert data["written"] is False and "+1. If a refund" in data["diff"]


def test_publish_a_local_ticket_needs_no_network(repo, monkeypatch):
    from earsie.providers import http

    monkeypatch.setattr(http, "_send", lambda *a: pytest.fail("no network expected"))
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", SENTENCE)
    run("approve", "LOC-1.1")
    r = publish_yes("LOC-1")
    assert r.exit_code == 0, r.output
    data = json.loads((repo / "tickets" / "LOC-1.json").read_text())
    assert data["description"] == f"All refunds.\n\n## Requirements (EARS)\n\n1. {SENTENCE}\n"
    assert "source unchanged" in run("trace", "LOC-1.1").output
