import json

from tests.conftest import run

ISSUE = {
    "identifier": "ENG-12",
    "title": "Refund approval",
    "description": "Refunds over 500 EUR need a manager.\n",
    "state": {"name": "In Progress"},
    "labels": {"nodes": [{"name": "billing"}]},
    "url": "https://linear.app/acme/issue/ENG-12",
    "updatedAt": "2026-11-20T10:00:00Z",
}
SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."


def imp(payload):
    return run("import", input=json.dumps(payload))


def add(*extra):
    return run("new", "-c", "billing-app", "-f", "refunds", "--source", "ENG-12", *extra)


def test_import_stores_a_snapshot(repo):
    r = imp(ISSUE)
    assert r.exit_code == 0, r.output
    assert "ENG-12  new" in r.output
    snap = json.loads((repo / "sources" / "linear" / "ENG-12.json").read_text())
    assert snap["title"] == "Refund approval"
    assert snap["state"] == "In Progress"
    assert snap["labels"] == ["billing"]
    assert len(snap["hash"]) == 64
    assert "ENG-12  unchanged" in imp([ISSUE]).output


def test_import_accepts_file_list_and_wrapper(repo):
    other = ISSUE | {"identifier": "ENG-13", "state": "Todo", "labels": ["x"], "description": None}
    (repo / "issues.json").write_text(json.dumps({"issues": [ISSUE, other]}))
    r = run("import", "issues.json")
    assert r.exit_code == 0, r.output
    assert "2 issues stored" in r.output
    assert json.loads((repo / "sources" / "linear" / "ENG-13.json").read_text())["state"] == "Todo"


def test_import_rejects_bad_input(repo):
    assert run("import", input="not json").exit_code == 2
    r = imp({"title": "no id"})
    assert r.exit_code == 2 and "identifier" in r.output
    r = imp(ISSUE | {"identifier": "PLAT-3"})
    assert r.exit_code == 2 and "component prefix" in r.output
    assert not (repo / "sources").exists()


def test_new_from_source_derives_id_and_records_hash(repo):
    assert add("--text", SENTENCE).exit_code == 2  # not imported yet
    imp(ISSUE)
    r = add("--text", SENTENCE)
    assert r.exit_code == 0, r.output
    assert "ENG-12.1" in r.output
    assert "ENG-12.2" in add("--response", "log each refund").output
    text = (repo / "requirements" / "billing-app" / "refunds.md").read_text()
    snap = json.loads((repo / "sources" / "linear" / "ENG-12.json").read_text())
    assert (
        f"### ENG-12.1\n{SENTENCE}\n\n- status: draft\n- source: ENG-12 @ {snap['hash'][:7]}"
        in text
    )
    assert run("check").exit_code == 0


def test_new_text_is_checked(repo):
    r = run("new", "-c", "platform", "-f", "x", "--text", "The platform must work.")
    assert r.exit_code == 1 and "ears-no-shall" in r.output
    assert run("new", "-c", "platform", "-f", "x", "--text", "x", "--when", "y").exit_code == 2


def test_drift_is_flagged_shown_and_cleared(repo):
    imp(ISSUE)
    add("--text", SENTENCE)
    changed = ISSUE | {"description": "Refunds over 300 EUR need a manager.\n"}

    r = imp(changed)
    assert "ENG-12  changed" in r.output
    assert "source changed, review needed: ENG-12.1" in r.output
    assert "-Refunds over 500 EUR need a manager." in r.output
    assert "+Refunds over 300 EUR need a manager." in r.output

    check = json.loads(run("check", "--json").output)
    assert [f["rule"] for f in check["requirements"][0]["findings"]] == ["source-changed"]
    assert check["summary"]["errors"] == 0
    assert "[source changed]" in run("list").output

    before = (repo / "requirements" / "billing-app" / "refunds.md").read_text()
    r = run("trace", "ENG-12.1")
    assert "SOURCE CHANGED" in r.output and "+Refunds over 300 EUR" in r.output
    data = json.loads(run("trace", "ENG-12", "--json").output)
    assert data["issue"]["title"] == "Refund approval"
    assert data["requirements"][0]["source_state"] == "changed"
    assert (repo / "requirements" / "billing-app" / "refunds.md").read_text() == before

    r = run("trace", "ENG-12.1", "--reviewed")
    assert "Marked ENG-12.1 as reviewed" in r.output
    assert "source unchanged" in run("trace", "ENG-12").output
    assert json.loads(run("check", "--json").output)["summary"]["warnings"] == 0
    after = (repo / "requirements" / "billing-app" / "refunds.md").read_text()
    assert after.replace(after.split("@ ")[1][:7], "") == before.replace(
        before.split("@ ")[1][:7], ""
    )


def test_trace_without_snapshot_and_unknown_id(repo):
    imp(ISSUE)
    add("--text", SENTENCE)
    for f in (repo / "sources" / "linear").iterdir():
        f.unlink()
    r = run("trace", "ENG-12.1")
    assert r.exit_code == 0
    assert "snapshot not found; re-import ENG-12" in r.output
    assert run("trace", "ENG-99").exit_code == 2

    run("new", "-c", "platform", "-f", "login", "--response", "hash each password")
    assert "no source issue" in run("trace", "PLAT-001").output


def test_changed_without_old_snapshot_says_so(repo):
    imp(ISSUE)
    add("--text", SENTENCE)
    for f in (repo / "sources" / "linear").iterdir():
        f.unlink()
    imp(ISSUE | {"title": "Refund approvals"})
    r = run("trace", "ENG-12.1")
    assert "SOURCE CHANGED" in r.output and "cannot be shown" in r.output


def test_list_views(repo):
    imp(ISSUE)
    add("--text", SENTENCE)
    run("new", "-c", "platform", "-f", "login", "--when", "a user signs in", "--response", "log it")
    run("new", "-c", "platform", "-f", "login", "--response", "hash each password")

    out = run("list").output
    assert "billing-app (1)" in out and "platform (2)" in out
    assert "platform/login (2)" in run("list", "--by", "feature").output
    out = run("list", "--by", "pattern").output
    assert "unwanted-behaviour (1)" in out and "event-driven (1)" in out and "ubiquitous (1)" in out
    out = run("list", "--by", "source").output
    assert "ENG-12 (1)" in out and "(no source) (2)" in out

    run("approve", "PLAT-002")
    data = json.loads(run("list", "--by", "status", "--json").output)
    assert {g["name"]: len(g["requirements"]) for g in data["groups"]} == {
        "approved": 1,
        "draft": 2,
    }
    data = json.loads(run("list", "--status", "draft", "-c", "platform", "--json").output)
    assert [r["id"] for g in data["groups"] for r in g["requirements"]] == ["PLAT-001"]
    assert run("list", "--by", "colour").exit_code == 2


def test_approve_and_deprecate(repo):
    run("new", "-c", "platform", "-f", "login", "--response", "hash each password")
    f = repo / "requirements" / "platform" / "login.md"
    f.write_text(
        f.read_text() + "\nA note.\n\n### PLAT-002\nThe platform should work.\n\n- status: draft\n"
        "\n### PLAT-003\nThe platform shall log each sign-in.\n"
    )

    r = run("approve", "PLAT-001", "PLAT-002", "PLAT-003", "PLAT-999")
    assert r.exit_code == 1
    assert "PLAT-001: draft -> approved" in r.output
    assert "PLAT-002: not approved" in r.output and "ears-no-shall" in r.output
    assert "PLAT-003: no status -> approved" in r.output
    assert "PLAT-999: not found" in r.output

    text = f.read_text()
    assert "hash each password.\n\n- status: approved\n\nA note.\n" in text
    assert "should work.\n\n- status: draft\n" in text
    assert text.endswith("log each sign-in.\n\n- status: approved\n")

    assert "PLAT-002: draft -> deprecated" in run("deprecate", "PLAT-002").output
    data = json.loads(run("check", "--json").output)
    assert [r["status"] for r in data["requirements"]] == ["approved", "deprecated", "approved"]
