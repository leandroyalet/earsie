import json

import pytest

from tests.conftest import run


def test_init_creates_layout_and_refuses_to_overwrite(repo):
    assert (repo / "earsie.toml").is_file()
    assert (repo / "requirements" / "billing-app").is_dir()
    assert (
        run("init", "--name", "x", "--sources-dir", "s", "--component", "a:A:the a").exit_code == 2
    )


def test_new_writes_a_draft_and_check_passes(repo):
    r = run("new", "-c", "platform", "-f", "login", "--when", "a user signs in",
            "--response", "record the sign-in time")  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "PLAT-001" in r.output
    text = (repo / "requirements" / "platform" / "login.md").read_text()
    assert "### PLAT-001\nWhen a user signs in, the platform shall record the sign-in time." in text
    assert "- status: draft" in text

    r = run("check", "--json")
    assert r.exit_code == 0
    data = json.loads(r.output)
    assert data["summary"] == {"checked": 1, "errors": 0, "warnings": 0}
    assert data["requirements"][0]["pattern"] == "event-driven"


def test_new_refuses_errors_and_writes_nothing(repo):
    r = run("new", "-c", "platform", "-f", "login", "--subject", "the database",
            "--response", "store orders")  # fmt: skip
    assert r.exit_code == 1
    assert "ears-subject" in r.output
    assert not (repo / "requirements" / "platform" / "login.md").exists()


def test_new_interactive(repo):
    answers = "\n".join(["billing-app", "refunds", "unwanted-behaviour",
                         "a refund exceeds 500 EUR", "require manager approval"])  # fmt: skip
    r = run("new", input=answers + "\n")
    assert r.exit_code == 0, r.output
    text = (repo / "requirements" / "billing-app" / "refunds.md").read_text()
    assert (
        "If a refund exceeds 500 EUR, then the billing app shall require manager approval." in text
    )
    assert "### BILL-001" in text


def test_ids_are_never_reused(repo):
    args = ("new", "-c", "platform", "-f", "login", "--response", "hash each password")
    assert "PLAT-001" in run(*args).output
    (repo / "requirements" / "platform" / "login.md").unlink()
    assert "PLAT-002" in run(*args).output


def test_check_reports_errors_warnings_and_exit_code(repo):
    f = repo / "requirements" / "platform" / "login.md"
    f.write_text(
        "# Login\n\n"
        "### PLAT-001\nThe platform should be fast.\n\n- status: draft\n\n"
        "### PLAT-002\nThe platform shall respond quickly.\n\n- status: approved\n\n"
        "Notes: the platform shall be ignored here.\n\n"
        "### ENG-12.1\nWhen a user signs out, the platform shall end the session.\n\n"
        "- status: draft\n- source: ENG-12 @ 3f9a1c2\n\n"
        "### PLAT-002\nThe platform shall hash each password.\n\n- status: done\n\n"
        "### Overview\n"
    )
    r = run("check", "--json")
    assert r.exit_code == 1
    data = json.loads(r.output)
    by_line = {q["line"]: [x["rule"] for x in q["findings"]] for q in data["requirements"]}
    assert by_line == {
        3: ["ears-no-shall"],
        8: ["format-duplicate-id", "approval-unrecorded", "unmeasurable"],
        15: ["snapshot-missing"],  # ENG-12 was never fetched
        21: ["format-duplicate-id", "format-status"],
    }
    assert [p["rule"] for p in data["file_problems"]] == ["format-id"]
    assert data["summary"] == {"checked": 4, "errors": 5, "warnings": 3}

    text = run("check").output
    assert "requirements/platform/login.md:3  PLAT-001  [not EARS]" in text
    assert "4 requirements checked: 5 errors, 3 warnings" in text


def test_check_source_and_component_rules(repo):
    (repo / "requirements" / "misc").mkdir()
    (repo / "requirements" / "misc" / "x.md").write_text(
        "### ENG-7.1\nThe platform shall hash each password.\n\n- status: draft\n\n"
        "### ZZZ-001\nThe platform shall hash each token.\n\n- status: draft\n"
    )
    data = json.loads(run("check", "--json").output)
    found = [[x["rule"] for x in q["findings"]] for q in data["requirements"]]
    assert found == [["format-source", "format-component"], ["format-id", "format-component"]]


def test_check_text_and_rule_severity_config(repo):
    r = run("check", "--text", "The platform shall respond quickly.")
    assert r.exit_code == 0 and "unmeasurable" in r.output

    with (repo / "earsie.toml").open("a") as f:
        f.write('\n[rules]\nunmeasurable = "error"\nvague-term = "off"\n')
    # the template already has a [rules] table; replace it to keep the file valid
    cfg = (repo / "earsie.toml").read_text().replace("[rules]\n# Quality", "# Quality", 1)
    (repo / "earsie.toml").write_text(cfg)

    assert run("check", "--text", "The platform shall respond quickly.").exit_code == 1
    r = run("check", "--text", "The platform shall be user-friendly.")
    assert r.exit_code == 0 and "vague-term" not in r.output


def test_check_path_filter(repo):
    run("new", "-c", "platform", "-f", "login", "--response", "hash each password")
    run("new", "-c", "billing-app", "-f", "refunds", "--response", "log each refund")
    data = json.loads(run("check", "requirements/billing-app", "--json").output)
    assert [q["id"] for q in data["requirements"]] == ["BILL-001"]


def test_outside_a_repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = run("check")
    assert r.exit_code == 2 and "earsie init" in r.output


@pytest.mark.parametrize("repo", ["project"], indirect=True)  # a skill copy is in a repository
def test_init_installs_the_skill_only_when_asked_and_can_refresh_it(repo):
    skill = repo.parent / ".claude" / "skills" / "earsie" / "SKILL.md"
    assert not skill.exists()
    assert run("init", "--update-skill").exit_code == 0
    text = skill.read_text()
    assert text.startswith("---\nname: earsie\n")
    assert "is up to date" in run("init", "--update-skill").output
    skill.write_text("my own edits")
    r = run("init", "--update-skill")  # an edited copy is kept unless --force
    assert r.exit_code == 1 and "--force" in r.output
    assert skill.read_text() == "my own edits"
    r = run("init", "--update-skill", "--force")
    assert r.exit_code == 0, r.output
    assert skill.read_text() == text
    assert (repo / "earsie.toml").read_text().startswith("# earsie configuration")


def test_update_skill_needs_a_repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert run("init", "--update-skill").exit_code == 2


def test_template_lists_every_configurable_rule(repo):
    from earsie.core.rules import QUALITY_RULES

    template = (repo / "earsie.toml").read_text()
    from earsie.core.policy import POLICY_RULES

    for rule in (*QUALITY_RULES, "source-changed", *POLICY_RULES):
        assert f'# {rule} = "warning"' in template


def test_misplaced_clause_is_reported_by_check(repo):
    r = run("check", "--text", "The platform shall send the invoice when the order ships.")
    assert r.exit_code == 0 and "misplaced-clause" in r.output


def test_move_keeps_id_metadata_and_notes(repo):
    run("new", "-c", "platform", "-f", "login", "--response", "hash each password")
    run("new", "-c", "platform", "-f", "login", "--response", "log each sign-in")
    run("new", "-c", "platform", "-f", "login", "--response", "expire each session after 8 hours")
    src = repo / "requirements" / "platform" / "login.md"
    src.write_text(src.read_text().replace(
        "log each sign-in.\n\n- status: draft\n",
        "log each sign-in.\n\n- status: draft\n\nAgreed with security.\n",
    ))  # fmt: skip

    r = run("move", "PLAT-002", "PLAT-404", "-c", "billing-app", "-f", "Audit Trail")
    assert r.exit_code == 1
    assert (
        "PLAT-002: requirements/platform/login.md -> requirements/billing-app/audit-trail.md"
        in (r.output)
    )
    assert "PLAT-404: not found" in r.output
    assert (repo / "requirements" / "billing-app" / "audit-trail.md").read_text() == (
        "# Audit trail\n\n### PLAT-002\nThe platform shall log each sign-in.\n\n"
        "- status: draft\n\nAgreed with security.\n"
    )
    assert src.read_text() == (
        "# Login\n\n### PLAT-001\nThe platform shall hash each password.\n\n- status: draft\n\n"
        "### PLAT-003\nThe platform shall expire each session after 8 hours.\n\n- status: draft\n"
    )
    assert "already in" in run("move", "PLAT-002", "-c", "billing-app", "-f", "audit-trail").output
    assert run("move", "PLAT-001", "-c", "nope", "-f", "x").exit_code == 2
    # "the platform" is not a billing-app subject: the moved sentence needs its subject changed
    report = json.loads(run("check", "--json").output)
    assert report["summary"]["errors"] == 1
    assert "'The platform' is the subject of component platform" in json.dumps(report)
    # the moved ID is not handed out again
    assert "PLAT-004" in run("new", "-c", "platform", "-f", "login", "--response", "log it").output


def test_add_component(repo):
    r = run("add-component", "mobile-app:MOB:the mobile app")
    assert r.exit_code == 0, r.output
    assert (repo / "requirements" / "mobile-app").is_dir()
    toml = (repo / "earsie.toml").read_text()
    assert toml.index('folder = "mobile-app"') < toml.index("[rules]")
    r = run("new", "-c", "mobile-app", "-f", "home", "--response", "show the balance")
    assert r.exit_code == 0 and "MOB-001" in r.output
    assert "The mobile app shall show the balance." in r.output

    assert run("add-component", "mobile-app:MOB2:the app").exit_code == 2
    assert run("add-component", "tablet:MOB:the tablet app").exit_code == 2
    assert run("add-component", "Bad Name:X:the x").exit_code == 2
    assert (repo / "earsie.toml").read_text() == toml


def test_add_component_refuses_a_team_key_in_use(repo):
    run("import", input=json.dumps({"identifier": "ENG-1", "title": "T", "description": ""}))
    run("new", "-c", "platform", "-f", "x", "--source", "ENG-1", "--response", "log each event")
    r = run("add-component", "engine:ENG:the engine")
    assert r.exit_code == 2 and "team key" in r.output


def test_entry_with_metadata_but_no_sentence(repo):
    f = repo / "requirements" / "platform" / "login.md"
    f.write_text("# Login\n\n### PLAT-001\n\n- status: draft\n")
    data = json.loads(run("check", "--json").output)
    req = data["requirements"][0]
    assert req["text"] == "" and req["status"] == "draft"
    assert [x["rule"] for x in req["findings"]] == ["format-sentence"]


def test_multi_line_sentence_crlf_and_no_trailing_newline(repo):
    f = repo / "requirements" / "platform" / "login.md"
    f.write_bytes(
        b"# Login\r\n\r\n### PLAT-001\r\nWhen a user signs in,\r\n"
        b"the platform shall record the sign-in time.\r\n\r\n- status: draft"
    )
    data = json.loads(run("check", "--json").output)
    assert data["summary"] == {"checked": 1, "errors": 0, "warnings": 0}
    assert data["requirements"][0]["text"] == (
        "When a user signs in, the platform shall record the sign-in time."
    )
    assert run("approve", "PLAT-001").exit_code == 0
    data = json.loads(run("check", "--json").output)
    assert data["requirements"][0]["status"] == "approved"
    assert data["summary"]["errors"] == 0


def test_format_version(repo):
    from earsie.storage.config import FORMAT

    toml = (repo / "earsie.toml").read_text()
    assert f"format = {FORMAT}" in toml
    (repo / "earsie.toml").write_text(toml.replace(f"format = {FORMAT}", f"format = {FORMAT + 1}"))
    r = run("check")
    assert r.exit_code == 2 and "newer earsie" in r.output
    (repo / "earsie.toml").write_text(toml.replace(f"format = {FORMAT}\n", ""))
    assert run("check").exit_code == 0  # files from before the format key still load


def test_init_with_skill(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = run("init", "--scope", "project", "--name", "x", "--sources-dir", "s",
            "--component", "a:A:the a", "--skill")  # fmt: skip
    assert r.exit_code == 0 and (tmp_path / ".claude" / "skills" / "earsie" / "SKILL.md").exists()
