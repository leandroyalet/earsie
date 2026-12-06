import json
from pathlib import Path

import pytest

from earsie import __version__
from tests.conftest import run


def user_skill():
    return Path.home() / ".claude" / "skills" / "earsie" / "SKILL.md"


def test_install_is_idempotent_and_respects_edits(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = run("install")
    assert r.exit_code == 0 and f"Installed the earsie skill {__version__}" in r.output
    skill = user_skill()
    original = skill.read_text()
    assert original.startswith("---\nname: earsie\n")
    stamp = json.loads((skill.parent / ".earsie-install.json").read_text())
    assert stamp["version"] == __version__

    assert "is up to date" in run("install").output
    assert skill.read_text() == original

    # an older copy that earsie wrote is replaced
    old = "---\nname: earsie\n---\nold\n"
    skill.write_text(old)
    import hashlib

    (skill.parent / ".earsie-install.json").write_text(
        json.dumps({"version": "0.1.0", "sha256": hashlib.sha256(old.encode()).hexdigest()})
    )
    r = run("install")
    assert "Updated" in r.output and "from earsie 0.1.0" in r.output
    assert skill.read_text() == original

    # a copy the user edited is left alone unless --force
    skill.write_text(original + "\nMy own rule.\n")
    r = run("install")
    assert r.exit_code == 1 and "Left" in r.output and "--force" in r.output
    assert skill.read_text().endswith("My own rule.\n")
    assert run("install", "--force").exit_code == 0
    assert skill.read_text() == original


def test_install_into_a_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert run("install", "--project", ".").exit_code == 0
    assert (tmp_path / ".claude" / "skills" / "earsie" / "SKILL.md").exists()
    assert not user_skill().exists()


def checks(*args):
    r = run("doctor", "--json", *args)
    return r.exit_code, {c["name"]: c for c in json.loads(r.stdout)["checks"]}


def test_doctor_outside_a_repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, found = checks()
    assert code == 0
    assert found["skill"]["status"] == "warn" and "earsie install" in found["skill"]["detail"]
    assert found["workspace"]["status"] == "warn"
    assert "earsie init" in found["workspace"]["detail"]


def test_doctor_in_a_repo(repo, monkeypatch):
    run("install")
    code, found = checks()
    assert code == 0
    assert found["skill"]["status"] == "ok"
    assert found["earsie.toml"]["status"] == "ok"
    assert found["requirements"]["detail"].startswith("0 requirements, 0 scenarios")
    assert "linear" not in found  # no Linear in use, so no credential check

    run("import", input=json.dumps({"identifier": "ENG-1", "title": "T", "description": ""}))
    _, found = checks()
    assert found["linear"]["status"] == "warn"
    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_x")
    _, found = checks()
    assert found["linear"] == {"status": "ok", "name": "linear", "detail": "LINEAR_API_KEY is set"}
    assert "lin_api_x" not in run("doctor").output

    (repo / "ids.json").write_text("{broken")
    code, found = checks()
    assert code == 1 and found["id counters"]["status"] == "fail"


def test_doctor_reports_a_broken_config_and_online_failures(repo, monkeypatch):
    from tests.fake_linear import FakeLinear

    fake = FakeLinear(monkeypatch)
    fake.answer = lambda query, v: {"viewer": {"id": "u1"}}
    run("import", input=json.dumps({"identifier": "ENG-1", "title": "T", "description": ""}))
    _, found = checks("--online")
    assert found["linear access"]["status"] == "ok"

    from earsie.providers import http

    monkeypatch.setattr(http, "_send", lambda *a: (401, {}, b'{"errors": []}'))
    code, found = checks("--online")
    assert code == 1 and "rejected the API key" in found["linear access"]["detail"]

    (repo / "earsie.toml").write_text("format = 9\n[product]\nname = 'x'\n")
    code, found = checks()
    assert code == 1 and "newer earsie" in found["earsie.toml"]["detail"]


@pytest.mark.parametrize("repo", ["project"], indirect=True)  # a skill copy is in a repository
def test_doctor_says_which_skill_claude_code_uses(repo):
    project = repo.parent / ".claude" / "skills" / "earsie"
    project.mkdir(parents=True)
    (project / "SKILL.md").write_text("---\nname: earsie\n---\nmy own\n")

    # no user-level skill: the project copy is the one used
    _, found = checks()
    assert found["project skill"]["status"] == "warn"
    assert "the one Claude Code uses" in found["project skill"]["detail"]

    # a user-level skill takes precedence over a project skill of the same name
    run("install")
    _, found = checks()
    assert found["project skill"]["status"] == "warn"
    detail = found["project skill"]["detail"]
    assert "not used: your user-level skill takes precedence" in detail
    assert "instead of your user-level skill" not in detail
