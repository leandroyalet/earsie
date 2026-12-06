import json

import pytest

from earsie.core import sections
from earsie.core.model import Ticket
from earsie.providers import http
from earsie.providers.base import RateLimited
from tests.conftest import run
from tests.test_sources import ISSUE, SENTENCE, add, imp, linear_answers


def append_config(repo, text):
    path = repo / "earsie.toml"
    toml = path.read_text()
    head, rules = toml.split("[rules]", 1)
    path.write_text(f"{head}{text}\n[rules]{rules}")


def test_snapshots_written_before_the_new_fields_still_load(repo):
    old = {
        "identifier": "ENG-12",
        "title": "Refund approval",
        "description": "Refunds over 500 EUR need a manager.\n",
        "state": "In Progress",
        "labels": ["billing"],
        "url": None,
        "updated_at": None,
        "fetched_at": "2026-11-20T10:00:00+00:00",
        "hash": Ticket.build(
            "ENG-12", "Refund approval", "Refunds over 500 EUR need a manager.\n"
        ).hash,
    }
    folder = repo / "sources" / "linear"
    folder.mkdir(parents=True)
    (folder / "ENG-12.json").write_text(json.dumps(old))
    assert add("--text", SENTENCE).exit_code == 0
    assert "source unchanged" in run("trace", "ENG-12").output
    assert "ENG-12  unchanged" in imp(ISSUE).output


def test_gherkin_section_is_also_ignored_by_the_hash_and_fences_are_respected():
    base = "Intro.\n\n## Notes\n\nKeep me.\n"
    reqs = sections.render_requirements(["The platform shall log each refund."])
    scen = sections.render_scenarios(["Scenario: refund\n  # a comment\n  Then it is logged"])
    full = sections.with_sections(base, [reqs, scen])
    assert full.index("## Requirements (EARS)") < full.index("## Acceptance criteria (Gherkin)")
    assert "```gherkin\nScenario: refund\n  # a comment\n" in full
    assert sections.strip_sections(full) == "Intro.\n\n## Notes\n\nKeep me."
    assert sections.content_hash("T", full) == sections.content_hash("T", base)
    # replacing keeps one copy of each section
    again = sections.with_sections(full, [reqs, scen])
    assert again == full

    fenced = "Intro.\n\n```md\n## Requirements (EARS)\n```\n"
    assert sections.strip_sections(fenced) == fenced


def test_github_repo_keys_and_references(repo, monkeypatch):
    append_config(
        repo,
        '[providers.github]\nrepos = [{ repo = "acme/billing", key = "BGH" }]\n',
    )
    assert run("check").exit_code == 0
    r = run("fetch", "acme/other#3")
    assert r.exit_code == 2 and "has no key in earsie.toml" in r.output
    r = run("fetch", "acme/billing#x")
    assert r.exit_code == 2

    from earsie.services.tickets import resolve_key
    from earsie.storage import config, tickets

    cfg = config.load(repo)
    assert resolve_key(cfg, "ACME/Billing#7") == "BGH-7"
    assert tickets.provider_for(cfg, "BGH-7") == "github"
    assert tickets.provider_for(cfg, "LOC-2") == "local"
    assert tickets.provider_for(cfg, "ENG-2") == "linear"


@pytest.mark.parametrize(
    ("block", "message"),
    [
        ('[providers.github]\nrepos = [{ repo = "acme/billing", key = "PLAT" }]\n', "PLAT"),
        ('[providers.github]\nrepos = [{ repo = "billing", key = "BGH" }]\n', "owner/name"),
        ('[providers.local]\nkey = "BILL"\n', "BILL"),
        ('[providers.local]\nkey = "loc"\n', "upper-case"),
    ],
)
def test_provider_config_errors(repo, block, message):
    append_config(repo, block)
    r = run("check")
    assert r.exit_code == 2 and message in r.output


def test_fetch_keeps_parent_children_and_project(repo, monkeypatch):
    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_secret")
    issue = ISSUE | {
        "id": "uuid-12",
        "parent": {"identifier": "ENG-10"},
        "children": {"nodes": [{"identifier": "ENG-13"}]},
        "project": {"name": "Refunds"},
    }
    linear_answers(monkeypatch, issue=issue)
    assert run("fetch", "ENG-12").exit_code == 0
    snap = json.loads((repo / "sources" / "linear" / "ENG-12.json").read_text())
    assert snap["parent"] == "ENG-10" and snap["children"] == ["ENG-13"]
    assert snap["project"] == "Refunds" and snap["external_id"] == "uuid-12"
    data = json.loads(run("trace", "ENG-12", "--json").output)
    assert data["issue"]["parent"] == "ENG-10"


def test_fetch_children_follows_sub_tickets(repo, monkeypatch):
    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_secret")
    answers = {
        "ENG-10": ISSUE
        | {"identifier": "ENG-10", "children": {"nodes": [{"identifier": "ENG-12"}]}},
        "ENG-12": ISSUE | {"parent": {"identifier": "ENG-10"}},
    }

    def send(method, url, headers, body):
        key = json.loads(body)["variables"]["id"]
        return 200, {}, json.dumps({"data": {"issue": answers[key]}}).encode()

    monkeypatch.setattr(http, "_send", send)
    r = run("fetch", "ENG-10", "--children")
    assert r.exit_code == 0, r.output
    assert "ENG-10  new" in r.output and "ENG-12  new" in r.output


def test_reads_are_retried_once_and_writes_never(monkeypatch):
    sent = []

    def send(method, url, headers, body):
        sent.append(method)
        return (429, {"Retry-After": "0"}, b"{}") if len(sent) == 1 else (200, {}, b'{"ok": 1}')

    monkeypatch.setattr(http, "_send", send)
    monkeypatch.setattr(http, "sleep", lambda seconds: None)
    assert http.request("GET", "https://x", {}, retry=True).data == {"ok": 1}
    assert len(sent) == 2

    sent.clear()
    assert http.request("POST", "https://x", {}, {"a": 1}).status == 429
    assert len(sent) == 1


def test_linear_rate_limit_is_reported(repo, monkeypatch):
    from earsie.providers.linear import Linear

    linear_answers(
        monkeypatch,
        status=400,
        payload={"errors": [{"message": "slow down", "extensions": {"code": "RATELIMITED"}}]},
    )
    with pytest.raises(RateLimited):
        Linear("lin_api_x").get("ENG-1")
    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_x")
    assert run("fetch", "ENG-1").exit_code == 3


def test_a_local_ticket_can_be_closed_and_reopened(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    r = run("ticket", "edit", "LOC-1", "--state", "closed", "--json")
    out = json.loads(r.stdout)
    assert r.exit_code == 0 and out["ticket"]["state"] == "closed"
    assert out["outcome"] == "unchanged"  # the state is not part of the content hash
    assert (
        json.loads(run("ticket", "show", "LOC-1", "--json").stdout)["ticket"]["state"] == "closed"
    )
    run("ticket", "edit", "LOC-1", "--state", "open")
    assert json.loads(run("ticket", "show", "LOC-1", "--json").stdout)["ticket"]["state"] == "open"
    r = run("ticket", "edit", "LOC-1", "--state", "  ", "--json")
    assert (r.exit_code, json.loads(r.stdout)["error"]["code"]) == (2, "usage")
