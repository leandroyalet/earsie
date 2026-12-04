import json
import subprocess

import pytest

from tests.conftest import run
from tests.fake_github import FakeGitHub
from tests.test_tickets import append_config

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."


@pytest.fixture
def github(repo, monkeypatch):
    append_config(
        repo,
        "[providers.github]\n"
        'repos = [{ repo = "acme/billing", key = "BGH" }, { repo = "acme/web", key = "WEB" }]\n',
    )
    return FakeGitHub(monkeypatch)


def test_fetch_maps_keys_relations_and_type(github, repo):
    github.add("acme/billing", 1, "Refunds", kind="Feature")
    github.add(
        "acme/billing",
        2,
        "Manager approval",
        "Large refunds.",
        ["acceptance"],
        parent=("acme/billing", 1),
    )
    github.add("acme/other", 9, "Elsewhere", parent=("acme/billing", 1))
    r = run("fetch", "acme/billing#1", "--children")
    assert r.exit_code == 0, r.output
    assert "BGH-1  new" in r.output and "BGH-2  new" in r.output
    snap = json.loads((repo / "sources" / "github" / "BGH-1.json").read_text())
    assert snap["children"] == ["BGH-2", "acme/other#9"]  # a repo with no key keeps its reference
    assert snap["kind"] == "Feature" and snap["state"] == "open"
    assert snap["external_id"] == "acme/billing#1"
    child = json.loads((repo / "sources" / "github" / "BGH-2.json").read_text())
    assert child["parent"] == "BGH-1" and child["labels"] == ["acceptance"]
    assert github.writes() == []


def test_pull_requests_and_missing_issues_are_not_found(github):
    github.pulls.add(("acme/billing", 5))
    r = run("fetch", "BGH-5")
    assert r.exit_code == 3 and "is it a pull request?" in r.output


def test_old_servers_without_sub_issues(github, repo):
    github.relations = False
    github.add("acme/billing", 1, "Refunds")
    assert run("fetch", "BGH-1").exit_code == 0
    snap = json.loads((repo / "sources" / "github" / "BGH-1.json").read_text())
    assert snap["parent"] is None and snap["children"] == []
    r = run("ticket", "create", "github", "--repo", "acme/billing", "--title", "x",
            "--parent", "BGH-1", "--yes")  # fmt: skip
    assert r.exit_code == 3 and "no sub-issues" in r.output


def test_projects_lists_repos_across_pages(github):
    data = json.loads(run("projects", "github", "--json").output)
    assert len(data["projects"]) == 150
    github.all_repos[0] = "acme/billing"
    assert "BGH         repo      acme/billing" in run("projects", "github").output


def test_create_and_link(github):
    github.add("acme/billing", 1, "Refunds")
    r = run("ticket", "create", "github", "--title", "Approval", "--description", "Body.",
            "--parent", "BGH-1", "--label", "acceptance", "--yes")  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "Created BGH-2  Approval  https://github.com/acme/billing/issues/2" in r.output
    assert github.issues[("acme/billing", 2)]["parent"] == ("acme/billing", 1)
    assert github.issues[("acme/billing", 2)]["labels"] == ["acceptance"]

    github.add("acme/billing", 3, "Other parent")
    r = run("ticket", "link", "BGH-2", "--parent", "BGH-3", "--yes")
    assert r.exit_code == 1 and "already has the parent BGH-1" in r.output
    assert run("ticket", "link", "BGH-2", "--parent", "BGH-3", "--replace", "--yes").exit_code == 0
    assert github.issues[("acme/billing", 2)]["parent"] == ("acme/billing", 3)

    r = run("ticket", "create", "github", "--title", "x", "--yes")
    assert r.exit_code == 2 and "needs a repo" in r.output
    r = run("ticket", "create", "github", "--repo", "acme/unknown", "--title", "x", "--yes")
    assert r.exit_code == 2 and "has no key" in r.output
    r = run("ticket", "link", "BGH-2", "--parent", "ENG-1", "--yes")
    assert r.exit_code == 2 and "different trackers" in r.output


def test_publish_to_github(github, repo):
    github.add("acme/billing", 7, "Refund approval", "Refunds over 500 EUR need a manager.\r\n")
    assert run("fetch", "BGH-7").exit_code == 0
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "BGH-7", "--text", SENTENCE)
    run("approve", "BGH-7.1")
    r = run("publish", "BGH-7", "--yes")
    assert r.exit_code == 0, r.output
    assert github.issues[("acme/billing", 7)]["body"] == (
        f"Refunds over 500 EUR need a manager.\n\n## Requirements (EARS)\n\n1. {SENTENCE}\n"
    )
    assert "source unchanged" in run("trace", "BGH-7.1").output
    assert [w[0] for w in github.writes()] == ["PATCH"]


def test_publish_refuses_a_body_over_githubs_limit(github, repo):
    github.add("acme/billing", 7, "Big", "x" * 65530)
    run("fetch", "BGH-7")
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "BGH-7", "--text", SENTENCE)
    run("approve", "BGH-7.1")
    r = run("publish", "BGH-7", "--yes")
    assert r.exit_code == 1 and "65536" in r.output and github.writes() == []


def test_token_from_the_github_cli(github, monkeypatch):
    from earsie.providers import github as gh

    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.setattr(gh.shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(
        gh.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout="ghp_test\n", stderr=""),
    )
    github.add("acme/billing", 1, "Refunds")
    assert run("fetch", "BGH-1").exit_code == 0

    monkeypatch.setattr(gh.shutil, "which", lambda name: None)
    r = run("fetch", "BGH-1")
    assert r.exit_code == 3 and "gh auth login" in r.output


def test_github_errors(repo, monkeypatch):
    from earsie.providers import http

    append_config(repo, '[providers.github]\nrepos = [{ repo = "acme/billing", key = "BGH" }]\n')
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_bad")
    monkeypatch.setattr(http, "sleep", lambda s: None)
    answers = {
        401: ({}, {"message": "Bad credentials"}, "rejected the token"),
        403: ({"X-RateLimit-Remaining": "0"}, {"message": "API rate limit exceeded"}, "rate limit"),
    }
    for status, (headers, body, expected) in answers.items():
        monkeypatch.setattr(
            http, "_send", lambda *a, s=status, h=headers, b=body: (s, h, json.dumps(b).encode())
        )
        r = run("fetch", "BGH-1")
        assert r.exit_code == 3 and expected in r.output and "ghp_bad" not in r.output
