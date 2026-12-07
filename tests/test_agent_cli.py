"""The interface agents use: the JSON contract, exit codes, and the commands
added for it (edit, ticket show, config, check by ID)."""

import json
import re
from pathlib import Path

import pytest

from earsie.cli import EXIT_CODES, app
from earsie.services import install
from tests.conftest import publish_yes, run
from tests.fake_github import FakeGitHub
from tests.fake_linear import FakeLinear
from tests.test_tickets import append_config

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."
NEW_SENTENCE = "If a refund exceeds 800 EUR, then the billing app shall require manager approval."


def data(result):
    """The JSON object a command printed. stdout must hold nothing else."""
    return json.loads(result.stdout)


def local_requirement(description="Refunds over 500 EUR need a manager."):
    r = run("ticket", "create", "local", "--title", "Refund approval", "--label", "spec",
            "--description", description)  # fmt: skip
    assert r.exit_code == 0, r.output
    r = run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", SENTENCE)
    assert r.exit_code == 0, r.output
    return "LOC-1.1"


def refunds(repo):
    return repo / "requirements" / "billing-app" / "refunds.md"


# ---------------------------------------------------------------- the contract


JSON_COMMANDS = [
    ["doctor"],
    ["check"],
    ["check", "LOC-1.1"],
    ["check", "LOC-1"],
    ["check", "--text", SENTENCE],
    ["list"],
    ["trace", "LOC-1"],
    ["status", "LOC-1"],
    ["export", "LOC-1"],
    ["config"],
    ["ticket", "show", "LOC-1"],
    ["ticket", "list"],
    ["approve", "LOC-1.1"],
    ["deprecate", "LOC-1.1"],
    ["move", "LOC-1.1", "-c", "platform", "-f", "refunds"],
    ["edit", "LOC-1.1", "--text", NEW_SENTENCE],
    ["new", "-c", "platform", "-f", "login", "--response", "hash each password"],
    ["add-component", "mobile-app:MOB:the mobile app"],
    ["ticket", "edit", "LOC-1", "--title", "Refunds"],
    ["ticket", "link", "LOC-2", "--parent", "LOC-1"],
    ["ticket", "create", "github", "--repo", "acme/billing", "--title", "Not sent"],
    ["import", "-"],
    ["publish", "LOC-1"],
    ["check", "NOPE-9"],
    ["edit", "NOPE-9.1", "--text", SENTENCE],
    ["ticket", "show", "LOC-99"],
    ["status"],
    ["scenario", "add", "--text", "@LOC-1.1\nScenario: S\n  Given a\n  When b\n  Then c\n"],
    ["scenario", "add", "--text", "Scenario: Untagged\n  Then c\n"],
    ["scenario", "edit", "requirements/billing-app/refunds.feature", "S", "--text", "x"],
    ["assess"],
    ["assess", "LOC-1.1"],
    ["assess", "--text", SENTENCE],
    ["assess", "NOPE-9"],
    ["compare", "LOC-1"],
    ["compare", "--original", "x must be fast", "--to-text", SENTENCE],
    ["compare", "LOC-99"],
]


@pytest.mark.parametrize("args", JSON_COMMANDS, ids=lambda a: " ".join(a))
def test_every_command_prints_one_object_whose_success_matches_the_exit_code(repo, args):
    local_requirement()
    run("ticket", "create", "local", "--title", "Second")
    stdin = '{"identifier": "ENG-5", "title": "Imported"}' if args[0] == "import" else None
    r = run(*args, "--json", input=stdin)
    out = data(r)  # fails if anything but one JSON object is on stdout
    assert isinstance(out, dict)
    assert out["success"] is (r.exit_code == 0), r.stdout
    if "error" in out:
        assert set(out["error"]) == {"code", "message"}
        assert EXIT_CODES[out["error"]["code"]] == r.exit_code


def test_every_command_but_init_and_install_takes_json():
    """A new command must not be added without the contract."""
    import typer.main

    group = typer.main.get_command(app)
    missing = []

    def visit(cmd, path):
        subs = getattr(cmd, "commands", None)
        if subs:
            for name, sub in subs.items():
                visit(sub, [*path, name])
        elif path[-1] not in ("init", "install"):
            if not any("--json" in p.opts for p in cmd.params if hasattr(p, "opts")):
                missing.append(" ".join(path))

    visit(group, [])
    assert missing == []


def test_errors_carry_a_code_and_the_exit_code_of_its_kind(repo, tmp_path, monkeypatch):
    out = data(run("check", "NOPE-9", "--json"))
    assert out["error"]["code"] == "not_found"

    r = run("status", "LOC-404", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")

    r = run("new", "-c", "nowhere", "-f", "x", "--text", SENTENCE, "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage")

    r = run("check", "--bogus", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage")

    (repo / "earsie.toml").write_text("format = 99\n")
    r = run("check", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "config")

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    r = run("list", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "config")


def test_a_stored_ticket_that_cannot_be_read_is_a_data_error(repo):
    local_requirement()
    (repo / "tickets" / "LOC-1.json").write_text("{not json")
    r = run("ticket", "show", "LOC-1", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "data")


def test_without_json_errors_stay_text_on_stderr(repo):
    r = run("check", "NOPE-9")
    assert r.exit_code == 2
    assert r.stdout == ""
    assert "error: 'NOPE-9' is neither" in r.stderr


def test_validation_findings_are_a_result_not_an_error(repo):
    r = run("check", "--text", "The billing app shall be fast.", "--json")
    out = data(r)
    assert r.exit_code == 0 and out["valid"] is True  # a warning only
    assert [f["rule"] for f in out["requirements"][0]["findings"]] == ["vague-term"]

    r = run("check", "--text", "Refunds need a manager.", "--json")
    out = data(r)
    assert r.exit_code == 1 and out["success"] is False and out["valid"] is False
    assert "error" not in out
    assert out["requirements"][0]["pattern"] is None


def test_the_spec_example_shape(repo):
    req_id = local_requirement()
    out = data(run("check", req_id, "--json"))
    (row,) = out["requirements"]
    assert out["success"] is True and out["valid"] is True
    assert (row["id"], row["pattern"], row["findings"]) == (req_id, "unwanted-behaviour", [])


# ---------------------------------------------------------------- new


def test_new_with_json_writes_and_returns_the_id(repo):
    r = run("new", "-c", "platform", "-f", "login", "--when", "a user signs in",
            "--response", "record the sign-in time", "--json")  # fmt: skip
    out = data(r)
    assert r.exit_code == 0
    assert (out["written"], out["id"], out["file"], out["status"]) == (
        True, "PLAT-001", "requirements/platform/login.md", "draft",
    )  # fmt: skip
    assert out["pattern"] == "event-driven"


def test_new_with_json_never_asks(repo):
    r = run("new", "--json", input="platform\nlogin\n")
    out = data(r)
    assert r.exit_code == 2
    assert out["error"]["message"] == (
        "with --json, give --component, --feature, --text or --response"
    )
    assert not (repo / "requirements" / "platform" / "login.md").exists()


def test_new_with_json_and_errors_writes_nothing(repo):
    r = run("new", "-c", "platform", "-f", "login", "--text", "Logins are recorded.", "--json")
    out = data(r)
    assert r.exit_code == 1 and out["written"] is False and out["id"] is None
    assert out["valid"] is False
    assert not (repo / "requirements" / "platform" / "login.md").exists()


# ---------------------------------------------------------------- edit


def test_edit_replaces_only_the_sentence(repo):
    req_id = local_requirement()
    path = refunds(repo)
    path.write_text(path.read_text() + "\nA note the team wrote.\n")
    before = path.read_text()

    r = run("edit", req_id, "--text", NEW_SENTENCE)
    assert r.exit_code == 0, r.output
    assert f"Updated {req_id}" in r.stdout
    assert path.read_text() == before.replace(SENTENCE, NEW_SENTENCE)

    r = run("edit", req_id, "--text", NEW_SENTENCE, "--json")
    out = data(r)
    assert r.exit_code == 0 and out["written"] is False  # it already says this


def test_editing_an_approved_requirement_returns_it_to_draft(repo):
    req_id = local_requirement()
    assert run("approve", req_id).exit_code == 0
    out = data(run("edit", req_id, "--text", NEW_SENTENCE, "--json"))
    assert (out["status_before"], out["status"], out["written"]) == ("approved", "draft", True)
    text = refunds(repo).read_text()
    assert "- status: draft" in text and "- source: LOC-1 @" in text
    run("approve", req_id)
    assert "approved -> draft" in run("edit", req_id, "--text", SENTENCE).stdout


def test_edit_refuses_errors_and_deprecated_requirements(repo):
    req_id = local_requirement()
    before = refunds(repo).read_text()

    r = run("edit", req_id, "--text", "Refunds need a manager.", "--json")
    out = data(r)
    assert r.exit_code == 1 and out["written"] is False and out["valid"] is False
    assert out["problem"] == "not written: the sentence has errors"
    assert refunds(repo).read_text() == before

    run("deprecate", req_id)
    r = run("edit", req_id, "--text", NEW_SENTENCE, "--json")
    assert r.exit_code == 1 and data(r)["problem"].startswith("it is deprecated")
    assert NEW_SENTENCE not in refunds(repo).read_text()


def test_edit_keeps_crlf_and_fills_an_entry_with_no_sentence(repo):
    path = refunds(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"# Refunds\r\n\r\n### BILL-001\r\n- status: draft\r\n")
    r = run("edit", "BILL-001", "--text", SENTENCE)
    assert r.exit_code == 0, r.output
    assert path.read_bytes() == (
        f"# Refunds\r\n\r\n### BILL-001\r\n{SENTENCE}\r\n\r\n- status: draft\r\n".encode()
    )
    assert run("check", "BILL-001").exit_code == 0


# ---------------------------------------------------------------- check by ID


def test_check_by_requirement_id_or_ticket_key(repo):
    req_id = local_requirement()
    run("new", "-c", "platform", "-f", "login", "--response", "hash each password")
    feature = refunds(repo).with_suffix(".feature")
    feature.write_text(
        "Feature: Refunds\n\n"
        f"  @{req_id} @draft\n  Scenario: A large refund waits\n"
        "    Given an order of 800 EUR\n    When a full refund is asked\n"
        "    Then the refund waits for a manager\n"
    )

    out = data(run("check", req_id, "--json"))
    assert [r["id"] for r in out["requirements"]] == [req_id]
    assert [s["name"] for s in out["scenarios"]] == ["A large refund waits"]
    assert out["tickets"] == []

    out = data(run("check", "LOC-1", "--json"))
    assert [r["id"] for r in out["requirements"]] == [req_id]
    assert [t["id"] for t in out["tickets"]] == ["LOC-1"]

    r = run("check", "requirements", req_id)
    assert r.exit_code == 2 and "paths or IDs, not both" in r.stderr


# ---------------------------------------------------------------- ticket show / config


def test_ticket_show_gives_the_description_policy_and_requirements(repo):
    req_id = local_requirement("Refunds over 500 EUR need a manager.\n\nAsked by finance.")
    out = data(run("ticket", "show", "loc-1", "--json"))
    t = out["ticket"]
    assert (t["id"], t["provider"], t["labels"]) == ("LOC-1", "local", ["spec"])
    assert t["description"] == "Refunds over 500 EUR need a manager.\n\nAsked by finance."
    assert out["policy"]["name"] == "default"
    assert out["requirements"] == [{"id": req_id, "status": "draft"}]

    text = run("ticket", "show", "LOC-1").stdout
    assert "Asked by finance." in text and f"{req_id} (draft)" in text


def test_config_shows_what_earsie_reads(repo):
    append_config(repo, '[providers.github]\nrepos = [{ repo = "acme/billing", key = "BGH" }]\n')
    out = data(run("config", "--json"))["config"]
    assert out["product"]["name"] == "acme"
    assert [c["prefix"] for c in out["components"]] == ["PLAT", "BILL"]
    assert set(out["policies"]) >= {"default", "none"}
    assert out["providers"]["github"]["repos"] == [{"repo": "acme/billing", "key": "BGH"}]
    assert "acme/billing -> BGH" in run("config").stdout


# ---------------------------------------------------------------- trackers


@pytest.fixture
def github(repo, monkeypatch):
    append_config(repo, '[providers.github]\nrepos = [{ repo = "acme/billing", key = "BGH" }]\n')
    return FakeGitHub(monkeypatch)


def test_fetch_and_publish_on_github_with_json(github, repo):
    github.add("acme/billing", 7, "Refund approval", "Refunds over 500 EUR need a manager.")
    out = data(run("fetch", "acme/billing#7", "--json"))
    assert out["tickets"] == [
        {"id": "BGH-7", "provider": "github", "title": "Refund approval", "outcome": "new",
         "source_changed": [], "diff": None, "policy_changed": None}
    ]  # fmt: skip
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "BGH-7", "--text", SENTENCE)

    r = run("publish", "BGH-7", "--json")
    out = data(r)
    assert r.exit_code == 1 and out["success"] is False and out["written"] is False
    assert out["blocked"] == ["no approved requirements are derived from BGH-7 (1 still draft)"]

    run("approve", "BGH-7.1")
    out = data(run("publish", "BGH-7", "--json"))
    assert out["success"] is True and out["written"] is False and "+1. If a refund" in out["diff"]
    assert github.writes() == []

    out = data(publish_yes("BGH-7", "--json"))
    assert out["written"] is True
    assert [w[0] for w in github.writes()] == ["PATCH"]


def test_ticket_create_with_json_sends_nothing_without_yes(github):
    r = run("ticket", "create", "github", "--repo", "acme/billing", "--title", "Refunds",
            "--label", "spec", "--json")  # fmt: skip
    out = data(r)
    assert out["created"] is False and out["would_create"]["labels"] == ["spec"]
    assert github.writes() == []

    out = data(run("ticket", "create", "github", "--repo", "acme/billing", "--title", "Refunds",
                   "--yes", "--json"))  # fmt: skip
    assert out["created"] is True and out["ticket"]["id"].startswith("BGH-")
    assert len(github.writes()) >= 1


def test_a_tracker_failure_is_code_tracker_and_exit_3(github):
    r = run("fetch", "BGH-404", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (3, "tracker")


def test_linear_without_a_key_is_an_auth_error(repo):
    r = run("fetch", "ENG-1", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (3, "auth")
    assert "LINEAR_API_KEY" in data(r)["error"]["message"]


def test_fetch_from_linear_with_json(repo, monkeypatch):
    linear = FakeLinear(monkeypatch)
    linear.add("ENG-12", "Refund approval", "Refunds over 500 EUR need a manager.")
    out = data(run("fetch", "ENG-12", "--json"))
    assert [(t["id"], t["provider"], t["outcome"]) for t in out["tickets"]] == [
        ("ENG-12", "linear", "new")
    ]
    out = data(run("ticket", "show", "ENG-12", "--json"))
    assert out["ticket"]["description"] == "Refunds over 500 EUR need a manager."
    assert linear.mutations() == []


# ---------------------------------------------------------------- skill


def test_every_command_the_skill_names_exists():
    import typer.main

    group = typer.main.get_command(app)
    text = install.packaged_skill()
    # Commands in code: after a backtick, or at the start of a line in a block.
    named = set(re.findall(r"(?:^|`)earsie ([a-z][a-z-]+)(?: ([a-z]+))?", text, re.M))
    assert {("edit", ""), ("config", "")} <= named
    for command, sub in named:
        assert command in group.commands, command
        cmd = group.commands[command]
        if getattr(cmd, "commands", None) and sub:
            assert sub in cmd.commands, f"{command} {sub}"


@pytest.mark.parametrize("commit", ["41ce712", "9d85bac"])  # 0.2.1, 0.3.0
def test_the_skill_of_earlier_releases_counts_as_outdated(tmp_path, commit):
    import subprocess

    root = Path(__file__).resolve().parent.parent
    old = subprocess.run(
        ["git", "show", f"{commit}:src/earsie/skill/SKILL.md"],
        cwd=root, capture_output=True, check=False,
    )  # fmt: skip
    if old.returncode != 0:
        pytest.skip("git history not available")
    folder = tmp_path / ".claude" / "skills" / "earsie"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_bytes(old.stdout)
    assert install.state(folder)[0] == "outdated"
