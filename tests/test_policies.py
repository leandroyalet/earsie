import json

import pytest

from earsie.core import policy
from earsie.core.model import Ticket
from tests.conftest import run
from tests.test_tickets import append_config

POLICIES = """
default_policy = "none"

[policies.epic]
ears = "optional"
gherkin = "none"

[policies.story]
ears = "required"
gherkin = "required"

[policies.spec]
ears = "required"
gherkin = "optional"

[[policy_rules]]
match = { has_children = true }
policy = "epic"

[[policy_rules]]
match = { labels_any = ["Acceptance"] }
policy = "story"

[[policy_rules]]
match = { labels_any = ["spec"], provider = "local" }
policy = "spec"

[tickets."LOC-4"]
policy = "story"
"""


def with_policies(repo):
    """Top-level keys first, then the tables, so no existing key moves into a table."""
    path = repo / "earsie.toml"
    toml = path.read_text()
    top, tables = POLICIES.lstrip().split("\n", 1)
    head, rest = toml.split("\n[", 1)
    path.write_text(f"{top}\n{head}\n{tables}\n[{rest}")


def ticket(**kw):
    return Ticket.build(kw.pop("key", "ENG-1"), "T", "", **kw)


def test_rule_matching():
    t = ticket(labels=["Spec", "billing"], parent="ENG-0", provider="github",
               external_id="acme/billing#1")  # fmt: skip
    assert policy.matches({"labels_any": ["spec"]}, t)
    assert not policy.matches({"labels_all": ["spec", "ux"]}, t)
    assert policy.matches({"has_parent": True, "has_children": False}, t)
    assert policy.matches({"repo": "ACME/billing", "team": "ENG"}, t)
    assert not policy.matches({"provider": "linear"}, t)
    assert policy.matches({}, t)


def test_evaluate_coverage():
    story = policy.Policy("story", "required", "required")
    c = policy.evaluate(story, "r", [("E-1.1", "draft")], set())
    assert [f.rule for f in c.findings] == ["policy-ears-missing", "policy-gherkin-missing"]
    assert "1 still draft" in c.findings[0].message
    c = policy.evaluate(story, "r", [("E-1.1", "approved"), ("E-1.2", "approved")], {"E-1.1"})
    assert [f.rule for f in c.findings] == ["policy-gherkin-missing"]
    assert "E-1.2" in c.findings[0].message and c.covered == ["E-1.1"]
    c = policy.evaluate(story, "r", [("E-1.1", "approved")], {"E-1.1"})
    assert c.complete
    none = policy.BUILTIN["none"]
    assert policy.evaluate(none, "r", [], set()).complete
    assert policy.evaluate(policy.BUILTIN["default"], "r", [], set()).complete


def test_local_tickets_tree_and_status(repo):
    with_policies(repo)
    r = run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    assert r.exit_code == 0, r.output
    assert "Created LOC-1" in r.output
    assert "LOC-2" in run("ticket", "create", "local", "--title", "Manager approval",
                          "--parent", "LOC-1", "--label", "acceptance").output  # fmt: skip
    assert "LOC-3" in run("ticket", "create", "local", "--title", "Refund log",
                          "--parent", "LOC-1", "--label", "spec").output  # fmt: skip
    run("ticket", "create", "local", "--title", "Plain")
    parent = json.loads((repo / ".earsie" / "tickets" / "LOC-1.json").read_text())
    assert parent["children"] == ["LOC-2", "LOC-3"]

    r = run("status", "LOC-1", "--tree")
    assert r.exit_code == 0, r.output
    out = r.output
    assert "LOC-1  Refunds  [complete]" in out and "epic  (policy rule 1" in out
    assert "  LOC-2  Manager approval  [incomplete]" in out
    assert 'story  (policy rule 2 (labels_any = ["Acceptance"]))' in out
    assert "policy-ears-missing" in out and "policy-gherkin-missing" in out
    assert "Gherkin   required no approved requirements to cover" in out
    assert "  LOC-3  Refund log  [incomplete]" in out and "spec  (policy rule 3" in out

    data = json.loads(run("status", "LOC-4", "--json").output)["tickets"][0]
    assert data["policy"]["name"] == "story" and "set for LOC-4" in data["policy"]["reason"]
    assert json.loads(run("status", "lOC-3", "--json").output)["tickets"][0]["id"] == "LOC-3"

    # requirements derived from a local ticket
    r = run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-3",
            "--response", "log each refund")  # fmt: skip
    assert r.exit_code == 0 and "LOC-3.1" in r.output, r.output
    run("approve", "LOC-3.1")
    out = run("status", "LOC-3").output
    assert "LOC-3  Refund log  [complete]" in out
    assert "Gherkin   optional 0 of 1 approved requirement covered" in out

    # check reports the policy findings of every stored ticket
    data = json.loads(run("check", "--json").output)
    by_id = {t["id"]: [f["rule"] for f in t["findings"]] for t in data["tickets"]}
    assert by_id == {
        "LOC-1": [],
        "LOC-2": ["policy-ears-missing", "policy-gherkin-missing"],
        "LOC-3": [],
        "LOC-4": ["policy-ears-missing", "policy-gherkin-missing"],
    }
    assert data["summary"]["warnings"] == 4
    assert "ticket LOC-2  [story]  Manager approval" in run("check").output
    # with paths, only the files are checked
    assert json.loads(run("check", "requirements", "--json").output)["tickets"] == []

    lines = run("ticket", "list").output
    assert "LOC-2  local   story" in lines and "(parent LOC-1)" in lines


def test_policy_rule_severity_and_status_of_unknown(repo):
    with_policies(repo)
    cfg = (
        (repo / "earsie.toml")
        .read_text()
        .replace(
            "[rules]\n",
            '[rules]\npolicy-gherkin-missing = "off"\npolicy-ears-missing = "error"\n',
            1,
        )
    )
    (repo / "earsie.toml").write_text(cfg)
    run("ticket", "create", "local", "--title", "A", "--label", "acceptance")
    r = run("check")
    assert r.exit_code == 1 and "policy-gherkin-missing" not in r.output
    assert run("status", "LOC-9").exit_code == 2


def test_local_ticket_edit_flags_requirements_and_relinks(repo):
    run("ticket", "create", "local", "--title", "A", "--description", "Old.")
    run("ticket", "create", "local", "--title", "B")
    run("ticket", "create", "local", "--title", "C")
    run("new", "-c", "platform", "-f", "x", "--source", "LOC-1", "--response", "log each event")
    r = run("ticket", "edit", "LOC-1", "--description", "New.")
    assert "LOC-1  changed  A" in r.output and "review needed: LOC-1.1" in r.output
    assert "-Old." in run("trace", "LOC-1.1").output

    assert run("ticket", "link", "LOC-1", "--parent", "LOC-2").exit_code == 0
    r = run("ticket", "link", "LOC-1", "--parent", "LOC-3")
    assert r.exit_code == 1 and "--replace" in r.output
    assert run("ticket", "link", "LOC-1", "--parent", "LOC-3", "--replace").exit_code == 0
    load = lambda k: json.loads((repo / ".earsie" / "tickets" / f"{k}.json").read_text())  # noqa: E731
    assert load("LOC-1")["parent"] == "LOC-3"
    assert load("LOC-2")["children"] == [] and load("LOC-3")["children"] == ["LOC-1"]
    assert run("ticket", "link", "LOC-1", "--parent", "LOC-1").exit_code == 2
    assert run("ticket", "edit", "ENG-1", "--title", "x").exit_code == 2


def test_remote_create_without_yes_sends_nothing(repo):
    r = run("ticket", "create", "linear", "--title", "New", "--team", "ENG", "--description", "D")
    assert r.exit_code == 0 and "Nothing sent" in r.output and "title: New" in r.output


@pytest.mark.parametrize(
    ("block", "message"),
    [
        ('default_policy = "missing"\n', "unknown policy"),
        ('[policies.x]\nears = "maybe"\n', '"required", "optional" or "none"'),
        ('[policies.x]\nears = "required"\ncolour = "red"\n', "unknown key colour"),
        ('[[policy_rules]]\nmatch = { label = ["x"] }\npolicy = "none"\n', "unknown match key"),
        ('[[policy_rules]]\nmatch = { has_parent = "yes" }\npolicy = "none"\n', "true or false"),
        ('[[policy_rules]]\nmatch = { labels_any = "x" }\npolicy = "none"\n', "list of strings"),
        ('[[policy_rules]]\nmatch = {}\npolicy = "epic"\n', "unknown policy 'epic'"),
        ('[tickets."ENG-1"]\npolicy = "nope"\n', "unknown policy"),
    ],
)
def test_policy_config_errors(repo, block, message):
    path = repo / "earsie.toml"
    if block.startswith("default_policy"):
        path.write_text(block + path.read_text())
    else:
        append_config(repo, block)
    r = run("check")
    assert r.exit_code == 2 and message in r.output, r.output


def test_a_fetch_that_changes_a_tickets_policy_says_so(repo):
    import json as _json

    from tests.conftest import run

    with_policies(repo)
    story = {
        "identifier": "ENG-7",
        "title": "Refunds",
        "description": "",
        "labels": {"nodes": [{"name": "Acceptance"}]},
    }
    run("import", input=_json.dumps(story))
    epic = {**story, "children": {"nodes": [{"identifier": "ENG-8"}]}}
    r = run("import", "--json", input=_json.dumps(epic))
    [row] = _json.loads(r.stdout)["tickets"]
    assert row["policy_changed"] == {"from": "story", "to": "epic"}
    r = run("import", input=_json.dumps(story))
    assert "policy changed: epic -> story" in r.stdout
    r = run("import", "--json", input=_json.dumps(story))
    assert _json.loads(r.stdout)["tickets"][0]["policy_changed"] is None
