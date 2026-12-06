"""0.3.1: parallel commands, safe publishing, and the limits of EARS as rules."""

import json
import os
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from earsie.core import sections
from earsie.core.ears import parse
from earsie.core.rules import quality
from earsie.storage import config, files, workspace
from tests.conftest import run

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."


def data(result):
    return json.loads(result.stdout)


# ---------------------------------------------------------------- lock and atomic writes


def test_parallel_new_commands_get_distinct_ids_and_all_are_written(repo):
    """Real processes, as an agent's parallel tool calls are."""
    cmd = [sys.executable, "-c", "from earsie.cli import app; app()"]

    def new(i):
        text = f"The billing app shall log refund {i}."
        args = [*cmd, "new", "-c", "billing-app", "-f", "audit", "--text", text, "--json"]
        out = subprocess.run(args, cwd=repo, capture_output=True, text=True, timeout=120)
        assert out.returncode == 0, out.stdout + out.stderr
        return json.loads(out.stdout)["id"]

    with ThreadPoolExecutor(max_workers=12) as pool:
        ids = list(pool.map(new, range(12)))
    assert len(set(ids)) == 12
    text = (repo / "requirements" / "billing-app" / "audit.md").read_text()
    assert sorted(ids) == sorted(line[4:] for line in text.splitlines() if line.startswith("### "))
    assert json.loads((repo / "ids.json").read_text())["BILL"] == 12


def test_a_held_lock_makes_a_writing_command_wait_then_give_up(repo, monkeypatch):
    monkeypatch.setattr(files, "LOCK_TIMEOUT", 0.2)
    with config.lock(config.load_location(workspace.resolve())):  # the one `new` takes
        r = run("new", "-c", "billing-app", "-f", "refunds", "--text", SENTENCE, "--json")
        assert (r.exit_code, data(r)["error"]["code"]) == (1, "conflict")
        assert "another earsie command" in data(r)["error"]["message"]
        assert run("check").exit_code == 0  # reading needs no lock
    assert not (repo / "requirements" / "billing-app" / "refunds.md").exists()
    assert run("new", "-c", "billing-app", "-f", "refunds", "--text", SENTENCE).exit_code == 0


def test_atomic_write_keeps_permissions_and_leaves_no_temporary_file(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("old")
    os.chmod(path, 0o640)
    files.write_text_atomic(path, "new")
    assert path.read_text() == "new"
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert os.listdir(tmp_path) == ["a.md"]


def test_a_failed_atomic_write_leaves_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "a.md"
    path.write_text("old")

    def boom(*a):
        raise OSError("disk full")

    monkeypatch.setattr(files.os, "replace", boom)
    with pytest.raises(OSError):
        files.write_text_atomic(path, "new")
    assert path.read_text() == "old" and os.listdir(tmp_path) == ["a.md"]


# ---------------------------------------------------------------- the published fence

DOC_STRING_SCENARIO = (
    "@ENG-1.1\nScenario: A receipt\n  Given a refund\n  When it is paid\n"
    "  Then the receipt reads\n    ```\n    Paid\n    ```\n"
)


@pytest.mark.parametrize("description", ["", "Refunds for all orders.", "Intro\n\n```\ncode\n```"])
def test_publishing_twice_gives_the_same_description(description):
    managed = [
        sections.render_requirements([SENTENCE]),
        sections.render_scenarios([DOC_STRING_SCENARIO]),
    ]
    once = sections.with_sections(description, managed)
    assert "````gherkin" in once  # longer than the ``` inside
    assert sections.with_sections(once, managed) == once
    assert sections.strip_sections(once).strip() == description.strip()
    assert sections.content_hash("T", once) == sections.content_hash("T", description)


# ---------------------------------------------------------------- publish --yes --plan


@pytest.fixture
def published(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", SENTENCE)
    run("approve", "LOC-1.1")
    return repo / "tickets" / "LOC-1.json"


def test_yes_needs_the_plan_of_the_preview(published):
    r = run("publish", "LOC-1", "--yes", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage")
    preview = data(run("publish", "LOC-1", "--json"))
    assert len(preview["plan"]) == 12 and preview["written"] is False
    r = run("publish", "LOC-1", "--yes", "--plan", preview["plan"], "--json")
    assert r.exit_code == 0 and data(r)["written"] is True
    assert "## Requirements (EARS)" in json.loads(published.read_text())["description"]
    again = data(run("publish", "LOC-1", "--json"))
    assert again["unchanged"] is True and again["plan"] is None


def test_a_change_after_the_preview_is_not_written(published):
    plan = data(run("publish", "LOC-1", "--json"))["plan"]
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1",
        "--text", "The billing app shall log each refund.")  # fmt: skip
    run("approve", "LOC-1.2")
    r = run("publish", "LOC-1", "--yes", "--plan", plan, "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (1, "conflict")
    assert "not the one reviewed" in data(r)["error"]["message"]
    assert json.loads(published.read_text())["description"] == "All refunds."


def test_nothing_approved_any_more_removes_the_published_sections(published):
    assert run("publish", "LOC-1", "--yes", "--plan",
               data(run("publish", "LOC-1", "--json"))["plan"]).exit_code == 0  # fmt: skip
    run("deprecate", "LOC-1.1")
    preview = data(run("publish", "LOC-1", "--json"))
    assert preview["removal"] is True and preview["blocked"] == []
    assert "-## Requirements (EARS)" in preview["diff"]
    r = run("publish", "LOC-1", "--yes", "--plan", preview["plan"])
    assert r.exit_code == 0, r.output
    assert json.loads(published.read_text())["description"] == "All refunds.\n"
    assert "blocked" in run("publish", "LOC-1").output  # nothing left to remove


# ---------------------------------------------------------------- EARS limits

SUBJECTS = ["the API", "the platform"]


def rules(sentence):
    p = parse(sentence, SUBJECTS)
    return [f.rule for f in p.findings + quality(p)]


@pytest.mark.parametrize(
    "sentence, rule",
    [
        ("When a request arrives, the platform or the API shall respond.", "ears-subject"),
        ("The platform and the API shall log each request.", "ears-subject"),
        ("The API shall log each request. This is required.", "multiple-sentences"),
        ("The API shall log each request; nothing else is kept.", "multiple-sentences"),
        ("When the user clicks Save or presses Enter, the API shall store the draft.",
         "multiple-triggers"),
        ("While the door is open and the alarm is set, when motion is detected and the "
         "light is off, the API shall sound the siren.", "too-many-conditions"),
        ("The API shall set the total = price * quantity.", "formula"),
        ("The API shall charge a fee calculated as 2% of the amount.", "formula"),
        ("The API shall be written in Python 3.12.", "constraint"),
        ("The API shall comply with PCI DSS 4.0.", "constraint"),
        ("The API shall reject the request unless the token is valid.", "misplaced-clause"),
    ],
)  # fmt: skip
def test_ears_limits_are_reported(sentence, rule):
    assert rule in rules(sentence)


@pytest.mark.parametrize(
    "sentence",
    [
        "The API shall log each request, e.g. GET calls, within 2 s.",
        "The API shall respond within 1.5 s.",
        "The API shall limit uploads to 10 MB/s.",
        "When a refund is requested, the API shall use the original payment method.",
        "The API shall use the space freed by the banner for the results.",
        "While the door is open and the alarm is set, when motion is detected, "
        "the API shall sound the siren.",
        "If the token is invalid, then the API shall reject the request.",
    ],
)
def test_ears_limits_leave_ordinary_requirements_alone(sentence):
    assert rules(sentence) == []


def test_each_component_has_its_own_subject(repo):
    r = run("new", "-c", "billing-app", "-f", "audit", "--text",
            "The platform shall log each refund.", "--json")  # fmt: skip
    out = data(r)
    assert r.exit_code == 1 and out["written"] is False
    message = next(f["message"] for f in out["findings"] if f["rule"] == "ears-subject")
    assert message.startswith("'The platform' is the subject of component platform")
    assert run("new", "-c", "platform", "-f", "audit", "--text",
               "The platform shall log each refund.").exit_code == 0  # fmt: skip


def write(repo, name, sentences):
    path = repo / "requirements" / "platform" / f"{name}.md"
    blocks = [f"### PLAT-{i:03d}\n{s}\n\n- status: draft\n" for i, s in enumerate(sentences, 1)]
    path.write_text(f"# {name}\n\n" + "\n".join(blocks))


def findings(repo, rule):
    report = data(run("check", "--json"))
    return [(r["id"], f["message"]) for r in report["requirements"] for f in r["findings"]
            if f["rule"] == rule]  # fmt: skip


def test_several_conditions_on_one_trigger_suggest_a_decision_table(repo):
    write(repo, "doors", [
        "While the door is open, when the alarm sounds, the platform shall flash the lights.",
        "While the door is closed, when the alarm sounds, the platform shall lock the door.",
        "Where a siren is fitted, when the alarm sounds, the platform shall sound the siren.",
        "When the alarm sounds, the platform shall log the time.",  # no condition: not counted
    ])  # fmt: skip
    [(rid, message)] = findings(repo, "decision-table")
    assert rid == "PLAT-001" and message.startswith("3 requirements (PLAT-001, PLAT-002, PLAT-003)")


def test_several_changes_of_state_suggest_a_state_diagram(repo):
    write(repo, "modes", [
        "When the user signs in, the platform shall enter the ready state.",
        "When the session expires, the platform shall return to the locked state.",
        "While in the ready state, when a fault occurs, the platform shall switch to safe mode.",
    ])  # fmt: skip
    [(rid, _)] = findings(repo, "state-machine")
    assert rid == "PLAT-001"
    write(repo, "modes", ["When the user signs in, the platform shall enter the ready state."])
    assert findings(repo, "state-machine") == []


def test_limit_rules_can_be_turned_off(repo):
    cfg = repo / "earsie.toml"
    cfg.write_text(cfg.read_text().replace("[rules]\n", '[rules]\nformula = "off"\n', 1))
    write(repo, "fees", ["The platform shall set the fee = amount * 0.02."])
    assert findings(repo, "formula") == []
