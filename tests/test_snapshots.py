"""Snapshots: in the workspace by default, reported when missing, quiet when unchanged."""

import json

import pytest

from earsie.storage import config
from tests.conftest import run, workspace_root

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."
ISSUE = {"identifier": "ENG-1", "title": "Refunds", "description": "All refunds.",
         "updatedAt": "2026-12-01T00:00:00Z"}  # fmt: skip


@pytest.mark.parametrize("scope", ["user", "project"])
def test_init_keeps_snapshots_in_the_workspace_by_default(tmp_path, monkeypatch, scope):
    monkeypatch.chdir(tmp_path)
    r = run("init", "--scope", scope, "--name", "acme", "--component", "api:API:the API",
            input="\n")  # fmt: skip
    assert r.exit_code == 0, r.output
    root = workspace_root()
    assert config.load(root).sources_dir == root / "sources"


def test_a_requirement_whose_ticket_has_no_snapshot_is_reported(repo):
    run("import", input=json.dumps(ISSUE))
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "ENG-1", "--text", SENTENCE)
    assert json.loads(run("check", "--json").stdout)["summary"]["warnings"] == 0
    snapshot = repo / "sources" / "linear" / "ENG-1.json"
    snapshot.unlink()
    report = json.loads(run("check", "--json").stdout)
    [finding] = report["requirements"][0]["findings"]
    assert finding["rule"] == "snapshot-missing" and finding["severity"] == "warning"
    assert "earsie fetch ENG-1" in finding["message"]


def test_storing_an_unchanged_ticket_does_not_rewrite_it(repo):
    run("import", input=json.dumps(ISSUE))
    snapshot = repo / "sources" / "linear" / "ENG-1.json"
    stored = json.loads(snapshot.read_text())
    snapshot.write_text(json.dumps({**stored, "fetched_at": "2000-01-01T00:00:00+00:00"}))
    before = snapshot.read_bytes()
    out = json.loads(run("import", "--json", input=json.dumps(ISSUE)).stdout)
    assert out["tickets"][0]["outcome"] == "unchanged"
    assert snapshot.read_bytes() == before
    # a change outside the content (labels, state) is still stored
    run("import", input=json.dumps({**ISSUE, "state": {"name": "Done"}}))
    assert json.loads(snapshot.read_text())["state"] == "Done"
