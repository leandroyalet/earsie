"""A preview of a tracker write refuses what the write itself would refuse."""

import json

import pytest

from tests.conftest import run

TRACKERS = (
    '[providers.github]\nrepos = [{ repo = "acme/billing", key = "BGH" }]\n\n'
    '[providers.linear]\nteams = ["ENG", "OPS"]\n'
)


@pytest.fixture
def trackers(repo):
    path = repo / "earsie.toml"
    path.write_text(path.read_text() + "\n" + TRACKERS)
    return repo


def preview(*args):
    r = run("ticket", *args, "--json")
    return r.exit_code, json.loads(r.stdout)


@pytest.mark.parametrize(
    "args, words",
    [
        (["create", "linear", "--title", "T", "--team", "NOPE"], "NOPE"),
        (["create", "linear", "--title", "T"], "--team"),
        (["create", "linear", "--title", "T", "--parent", "BGH-1"], "different trackers"),
        (["create", "linear", "--title", "T", "--parent", "not a key"], "not a ticket key"),
        (["create", "github", "--title", "T", "--repo", "foo/bar"], "foo/bar"),
        (["create", "github", "--title", "T"], "--repo"),
        (["link", "ENG-1", "--parent", "BGH-1"], "different trackers"),
        (["link", "ENG-1", "--parent", "ENG-1"], "itself"),
    ],
)
def test_previews_refuse_offline(trackers, args, words):
    code, out = preview(*args)
    assert (code, out["error"]["code"]) == (2, "usage"), out
    assert words in out["error"]["message"]


def test_a_preview_shows_what_would_be_sent(trackers):
    code, out = preview("create", "linear", "--title", "T", "--parent", "ops-4")
    assert code == 0 and out["created"] is False
    assert (out["would_create"]["scope"], out["would_create"]["parent"]) == ("OPS", "OPS-4")
    code, out = preview("create", "github", "--title", "T", "--parent", "BGH-2")
    assert code == 0 and out["would_create"]["scope"] == "acme/billing"
    code, out = preview("link", "eng-1", "--parent", "eng-2")
    assert code == 0 and (out["ticket"], out["parent"], out["linked"]) == ("ENG-1", "ENG-2", False)
