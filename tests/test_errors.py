"""Every failure under --json is one JSON object with an error code."""

import json
import os

import pytest

from earsie import __version__
from earsie.cli import EXIT_CODES
from tests.conftest import run

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."


def data(result):
    return json.loads(result.stdout)


def test_version():
    r = run("--version")
    assert (r.exit_code, r.stdout.strip()) == (0, f"earsie {__version__}")


@pytest.mark.parametrize(
    "field, value",
    [("labels", None), ("labels", "bug"), ("children", [1]), ("state", 3), ("parent", [])],
)
def test_a_hand_edited_ticket_with_wrong_types_is_a_data_error(repo, field, value):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    path = repo / ".earsie" / "tickets" / "LOC-1.json"
    stored = json.loads(path.read_text())
    path.write_text(json.dumps({**stored, field: value}))
    for args in (["ticket", "list"], ["status", "LOC-1"], ["ticket", "show", "LOC-1"]):
        r = run(*args, "--json")
        out = data(r)
        assert (r.exit_code, out["error"]["code"]) == (2, "data"), args
        assert f"'{field}'" in out["error"]["message"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_an_unreadable_requirements_file_is_a_data_error(repo):
    run("new", "-c", "billing-app", "-f", "refunds", "--text", SENTENCE)
    path = repo / "requirements" / "billing-app" / "refunds.md"
    path.chmod(0)
    try:
        r = run("check", "--json")
        assert (r.exit_code, data(r)["error"]["code"]) == (2, "data")
        assert "refunds.md" in data(r)["error"]["message"]
    finally:
        path.chmod(0o644)


def test_an_unexpected_failure_is_still_json(repo, monkeypatch):
    from earsie.services import check

    def boom(*a, **k):
        raise RuntimeError("something broke")

    monkeypatch.setattr(check, "check_repo", boom)
    monkeypatch.setattr("earsie.cli.check_repo", boom)
    r = run("check", "--json")
    out = data(r)
    assert (r.exit_code, out["success"], out["error"]["code"]) == (
        EXIT_CODES["internal"], False, "internal",
    )  # fmt: skip
    assert "RuntimeError: something broke" in out["error"]["message"]
