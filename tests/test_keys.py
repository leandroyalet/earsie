"""Ticket keys are read the same way by every command."""

import json

import pytest

from earsie.storage import config, tickets
from tests.conftest import run

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."


def data(result):
    return json.loads(result.stdout)


@pytest.fixture
def local(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    return repo


def test_new_source_accepts_any_case_and_records_the_key(local):
    r = run("new", "-c", "billing-app", "-f", "refunds", "--source", "loc-1", "--text", SENTENCE,
            "--json")  # fmt: skip
    assert r.exit_code == 0, r.stdout
    assert data(r)["id"] == "LOC-1.1"
    assert "- source: LOC-1 @ " in (local / "requirements/billing-app/refunds.md").read_text()


@pytest.mark.parametrize("ref", ["../../evil", "LOC-1/../../x", "loc", ""])
def test_new_source_refuses_what_is_not_a_key(local, ref):
    (local / "evil.json").write_text('{"identifier": "EVIL-1", "title": "x"}')
    r = run("new", "-c", "billing-app", "-f", "refunds", "--source", ref, "--text", SENTENCE,
            "--json")  # fmt: skip
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage")
    assert not (local / "requirements/billing-app/refunds.md").exists()


def test_check_and_export_accept_any_case(local):
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", SENTENCE)
    run("approve", "LOC-1.1")
    assert [r["id"] for r in data(run("check", "loc-1", "--json"))["requirements"]] == ["LOC-1.1"]
    assert [r["id"] for r in data(run("check", "loc-1.1", "--json"))["requirements"]] == ["LOC-1.1"]
    assert SENTENCE in run("export", "loc-1").stdout


def test_the_store_never_reads_a_path_given_as_a_key(local):
    cfg = config.load(local)
    (local / "sources" / "linear").mkdir(parents=True)
    (local / "evil.json").write_text('{"identifier": "EVIL-1", "title": "x"}')
    assert (local / "sources" / "linear" / "../../evil.json").exists()  # reachable as a path
    assert tickets.load(cfg, "../../evil") is None


def test_export_leaves_out_a_requirement_changed_after_approval_and_says_so(local):
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", SENTENCE)
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1",
        "--text", "The billing app shall log each refund.")  # fmt: skip
    run("approve", "LOC-1.1", "LOC-1.2")
    path = local / "requirements/billing-app/refunds.md"
    path.write_text(path.read_text().replace("500 EUR", "5 EUR"))
    r = run("export", "LOC-1")
    assert r.exit_code == 0
    assert "5 EUR" not in r.stdout and "log each refund" in r.stdout
    assert "LOC-1.1 changed after it was approved" in r.stderr
