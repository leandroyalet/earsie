"""Where earsie keeps a workspace, and how a command finds it.

A workspace is a directory with earsie.toml, requirements/, the ID counters,
local tickets and snapshots. By default it is the user's, in the user's data
directory, and code repositories are bound to it without a file in them. A
team can opt into a project workspace, kept in the repository's .earsie/
directory. Workspaces never share or merge data.
"""

import json
from pathlib import Path

import pytest

from earsie.storage import files, workspace
from tests.conftest import run

COMPONENTS = ["--component", "platform:PLAT:the platform", "--sources-dir", "sources"]
FIRST = "The platform shall hash each password."
SECOND = "The platform shall log each sign-in."


def data(result):
    return json.loads(result.stdout)


def config(*extra):
    r = run(*extra, "config", "--json") if extra else run("config", "--json")
    assert r.exit_code == 0, r.stdout
    return data(r)["config"]


def tree(path: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(path)): p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()
    }


@pytest.fixture
def app(tmp_path, monkeypatch):
    """A code repository that earsie must not write to unless asked."""
    code = tmp_path / "app"
    (code / "src").mkdir(parents=True)
    (code / "src" / "main.py").write_text("print('hi')\n")
    monkeypatch.chdir(code)
    return code


# ---------------------------------------------------------------- user directories


@pytest.mark.parametrize(
    "platform, env, config_dir, data_dir",
    [
        ("linux", {}, ".config/earsie", ".local/share/earsie"),
        ("linux", {"XDG_CONFIG_HOME": "/x/conf", "XDG_DATA_HOME": "/x/data"},
         "/x/conf/earsie", "/x/data/earsie"),
        ("linux", {"XDG_CONFIG_HOME": "relative"}, ".config/earsie", ".local/share/earsie"),
        ("darwin", {}, "Library/Application Support/earsie", "Library/Application Support/earsie"),
        ("darwin", {"XDG_DATA_HOME": "/x/data"}, "Library/Application Support/earsie",
         "/x/data/earsie"),
        ("win32", {"APPDATA": "C:/u/Roaming", "LOCALAPPDATA": "C:/u/Local"},
         "C:/u/Roaming/earsie", "C:/u/Local/earsie"),
        ("win32", {}, "AppData/Roaming/earsie", "AppData/Local/earsie"),
    ],
)  # fmt: skip
def test_user_directories_follow_the_platform(platform, env, config_dir, data_dir):
    home = Path("/home/u")

    def expected(path):  # C:/... is not absolute outside Windows, so not joined to home
        return Path(path) if path.startswith(("/", "C:")) else home / path

    got = workspace.user_dirs(platform, env, home)
    assert got == (expected(config_dir), expected(data_dir))


# ---------------------------------------------------------------- init


def test_init_makes_a_user_workspace_and_leaves_the_repository_alone(app):
    before = tree(app)
    r = run("init", "--name", "Acme Shop", *COMPONENTS)
    assert r.exit_code == 0, r.output
    assert tree(app) == before  # not one file in the code repository

    _, data_dir = workspace.user_dirs()
    root = data_dir / "workspaces" / "acme-shop"
    assert (root / "earsie.toml").is_file() and (root / "requirements" / "platform").is_dir()
    assert str(root) in r.output and "acme-shop" in r.output

    got = config()
    assert (got["scope"], got["workspace"], got["root"]) == ("user", "acme-shop", str(root))
    assert got["resolved_by"] == f"{app} is bound to workspace 'acme-shop'"

    assert run("new", "-c", "platform", "-f", "login", "--text", FIRST).exit_code == 0
    assert (root / "requirements" / "platform" / "login.md").is_file()
    assert (root / "ids.json").is_file() and not (root / ".earsie").exists()
    assert tree(app) == before


def test_init_with_project_scope_keeps_everything_in_dot_earsie(app):
    before = tree(app)
    r = run("init", "--scope", "project", "--name", "acme", *COMPONENTS)
    assert r.exit_code == 0, r.output
    added = set(tree(app)) - set(before)
    assert added == {".earsie/earsie.toml", ".earsie/.gitignore"}
    assert (app / ".earsie" / "requirements" / "platform").is_dir()
    assert (app / ".earsie" / ".gitignore").read_text() == "earsie.lock\n"

    got = config()
    assert (got["scope"], got["workspace"], got["root"]) == ("project", None, str(app / ".earsie"))
    assert got["resolved_by"] == f"found in {app}"
    assert workspace.user_workspaces() == []  # nothing in the user's directories

    run("new", "-c", "platform", "-f", "login", "--text", FIRST)
    assert (app / ".earsie" / "ids.json").is_file()
    assert (app / ".earsie" / "requirements" / "platform" / "login.md").is_file()


def test_init_refusals(app, tmp_path):
    assert run("init", "--name", "acme", *COMPONENTS).exit_code == 0
    r = run("init", "--name", "other", *COMPONENTS)  # would silently switch this directory
    assert r.exit_code == 2 and "already bound to workspace 'acme'" in r.output
    assert config()["workspace"] == "acme"

    other = tmp_path / "other"
    other.mkdir()
    r = run("init", str(other), "--name", "acme", *COMPONENTS)
    assert r.exit_code == 2 and "workspace 'acme' already exists" in r.output
    r = run("init", str(other), "--workspace-name", "Bad Name", "--name", "x", *COMPONENTS)
    assert r.exit_code == 2 and "lower-case" in r.output
    r = run("init", str(other), "--name", "y", *COMPONENTS, "--skill")
    assert r.exit_code == 2 and "earsie install" in r.output

    assert run("init", str(other), "--scope", "project", "--name", "p", *COMPONENTS).exit_code == 0
    r = run("init", str(other), "--scope", "project", "--name", "p", *COMPONENTS)
    assert r.exit_code == 2 and "already" in r.output
    r = run("init", str(other / "sub"), "--name", "z", *COMPONENTS)
    assert r.exit_code == 2 and "project workspace" in r.output
    assert workspace.user_workspaces() == ["acme"]


# ---------------------------------------------------------------- resolution


def two_workspaces(tmp_path):
    """Workspaces 'one' and 'two', bound to the code directories a and b."""
    dirs = {}
    for name in ("one", "two"):
        code = tmp_path / name
        code.mkdir()
        assert run("init", str(code), "--name", name, *COMPONENTS).exit_code == 0
        dirs[name] = code
    return dirs


def test_each_directory_uses_its_own_workspace_and_they_share_nothing(tmp_path, monkeypatch):
    dirs = two_workspaces(tmp_path)
    monkeypatch.chdir(dirs["one"])
    run("new", "-c", "platform", "-f", "login", "--text", FIRST)
    run("new", "-c", "platform", "-f", "login", "--text", SECOND)
    (dirs["two"] / "deep" / "er").mkdir(parents=True)
    monkeypatch.chdir(dirs["two"] / "deep" / "er")  # a subdirectory of a bound one
    assert config()["workspace"] == "two"
    assert data(run("list", "--json"))["groups"] == []
    r = run("new", "-c", "platform", "-f", "login", "--text", FIRST, "--json")
    assert data(r)["id"] == "PLAT-001"  # its own counters


def test_the_workspace_can_be_chosen_by_name(tmp_path, monkeypatch):
    dirs = two_workspaces(tmp_path)
    monkeypatch.chdir(dirs["one"])
    assert config("--workspace", "two")["workspace"] == "two"
    assert config("--workspace", "two")["resolved_by"] == "--workspace two"
    monkeypatch.setenv("EARSIE_WORKSPACE", "two")
    assert config()["resolved_by"] == "EARSIE_WORKSPACE=two"
    assert config("--workspace", "one")["workspace"] == "one"  # the option beats the variable
    r = run("--workspace", "three", "list", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "config")
    assert "'three'" in data(r)["error"]["message"] and "one, two" in data(r)["error"]["message"]


def test_a_project_workspace_wins_over_a_binding(tmp_path, monkeypatch):
    dirs = two_workspaces(tmp_path)
    code = dirs["one"]
    assert run("init", str(code), "--scope", "project", "--name", "p", *COMPONENTS).exit_code == 0
    monkeypatch.chdir(code)
    got = config()
    assert (got["scope"], got["resolved_by"]) == ("project", f"found in {code}")
    assert config("--workspace", "one")["scope"] == "user"  # unless chosen by name


def test_the_deepest_binding_wins(tmp_path, monkeypatch):
    dirs = two_workspaces(tmp_path)
    inner = dirs["one"] / "services" / "billing"
    inner.mkdir(parents=True)
    assert run("workspace", "bind", "two", str(inner)).exit_code == 0
    monkeypatch.chdir(inner / ".")
    assert config()["workspace"] == "two"
    monkeypatch.chdir(dirs["one"] / "services")
    assert config()["workspace"] == "one"


def test_outside_any_workspace_the_error_says_what_to_do(tmp_path, monkeypatch):
    two_workspaces(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    r = run("list", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "config")
    message = data(r)["error"]["message"]
    for hint in ("earsie init", "earsie workspace bind", "--workspace", "one, two"):
        assert hint in message


def test_a_legacy_workspace_still_works_where_it_is(app):
    (app / "earsie.toml").write_text(
        'format = 1\nsources_dir = ".earsie/sources"\n[product]\nname = "old"\n'
        '[[components]]\nfolder = "platform"\nprefix = "PLAT"\nsubjects = ["the platform"]\n'
    )
    got = config()
    assert (got["scope"], got["layout"], got["root"]) == ("project", "legacy", str(app))
    assert got["state_dir"] == str(app / ".earsie")
    run("new", "-c", "platform", "-f", "login", "--text", FIRST)
    assert (app / ".earsie" / "ids.json").is_file() and (app / "requirements").is_dir()


# ---------------------------------------------------------------- workspace commands


def test_workspace_list_bind_and_unbind(tmp_path, monkeypatch):
    dirs = two_workspaces(tmp_path)
    monkeypatch.chdir(dirs["one"])
    out = data(run("workspace", "list", "--json"))
    assert [(w["name"], w["bindings"], w["current"]) for w in out["workspaces"]] == [
        ("one", [str(dirs["one"])], True), ("two", [str(dirs["two"])], False),
    ]  # fmt: skip
    assert out["current"]["workspace"] == "one"

    extra = tmp_path / "extra"
    extra.mkdir()
    assert run("workspace", "bind", "one", str(extra)).exit_code == 0
    monkeypatch.chdir(extra)
    assert config()["workspace"] == "one"
    r = run("workspace", "unbind", "--json")
    assert r.exit_code == 0 and data(r)["unbound"] == str(extra)
    assert run("config", "--json").exit_code == 2

    r = run("workspace", "bind", "nope", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")
    r = run("workspace", "unbind", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")
    assert run("init", str(extra), "--scope", "project", "--name", "p", *COMPONENTS).exit_code == 0
    r = run("workspace", "bind", "one", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (1, "refused")
    assert "project workspace" in data(r)["error"]["message"]


def test_the_user_settings_hold_only_bindings(tmp_path, monkeypatch):
    dirs = two_workspaces(tmp_path)
    config_dir, _ = workspace.user_dirs()
    text = (config_dir / "config.toml").read_text()
    assert str(dirs["one"]) in text and str(dirs["two"]) in text
    import tomllib

    assert set(tomllib.loads(text)) == {"bindings"}


# ---------------------------------------------------------------- credentials


def test_no_credential_is_written_anywhere(tmp_path, monkeypatch, app):
    secret = "lin_api_SECRET_VALUE_12345"
    monkeypatch.setenv("LINEAR_API_KEY", secret)
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_SECRET_VALUE_67890")
    run("init", "--name", "acme", *COMPONENTS)
    run("init", str(tmp_path / "proj"), "--scope", "project", "--name", "p", *COMPONENTS)
    run("import", input=json.dumps({"identifier": "ENG-1", "title": "T", "description": ""}))
    run("doctor")
    config_dir, data_dir = workspace.user_dirs()
    for folder in (config_dir, data_dir, tmp_path):
        for path in folder.rglob("*"):
            if path.is_file():
                assert b"SECRET_VALUE" not in path.read_bytes(), path


# ---------------------------------------------------------------- the lock


def test_each_scope_locks_its_own_workspace(tmp_path, monkeypatch):
    dirs = two_workspaces(tmp_path)
    (dirs["one"] / ".git").mkdir()  # a user workspace never locks the code repository
    monkeypatch.chdir(dirs["one"])
    root = Path(config()["root"])
    assert files.lock_path(root, root, git=False) == root / "earsie.lock"
    assert run("new", "-c", "platform", "-f", "login", "--text", FIRST).exit_code == 0
    assert not (dirs["one"] / ".git" / "earsie.lock").exists()


# ---------------------------------------------------------------- migration


LEGACY = """\
format = 1
sources_dir = ".earsie/sources"

[product]
name = "Old Shop"

[[components]]
folder = "platform"
prefix = "PLAT"
subjects = ["the platform"]
"""


@pytest.fixture
def legacy(app):
    """A repository with a workspace in the old layout, with every kind of data."""
    (app / "earsie.toml").write_text(LEGACY)
    run("new", "-c", "platform", "-f", "login", "--text", FIRST)
    run("ticket", "create", "local", "--title", "Sign-in", "--description", "Log it.")
    run("import", input=json.dumps({"identifier": "ENG-1", "title": "T", "description": "d"}))
    assert (app / ".earsie" / "sources" / "linear" / "ENG-1.json").is_file()
    assert (app / ".earsie" / "tickets" / "LOC-1.json").is_file()
    return app


def test_migrate_previews_and_writes_nothing_without_yes(legacy):
    before = tree(legacy)
    r = run("migrate", "--to", "user", "--json")
    out = data(r)
    assert r.exit_code == 0 and out["written"] is False
    assert out["workspace"] == "old-shop" and "earsie.toml" in out["files"]
    assert tree(legacy) == before
    assert workspace.user_workspaces() == []


def test_migrate_to_user_copies_and_keeps_the_original(legacy):
    before = tree(legacy)
    r = run("migrate", "--to", "user", "--yes", "--json")
    out = data(r)
    assert r.exit_code == 0 and out["written"] is True, r.stdout
    assert tree(legacy) == before  # the repository is untouched
    assert "remove" in out["next"] and "earsie.toml" in out["next"]

    _, data_dir = workspace.user_dirs()
    root = data_dir / "workspaces" / "old-shop"
    assert (root / "requirements" / "platform" / "login.md").is_file()
    assert (root / "ids.json").is_file() and (root / "tickets" / "LOC-1.json").is_file()
    assert (root / "sources" / "linear" / "ENG-1.json").is_file()
    text = (root / "earsie.toml").read_text()
    assert "format = 2" in text and 'sources_dir = "sources"' in text

    assert config()["scope"] == "project"  # the repository's own files still win
    for name in ("earsie.toml", "requirements", ".earsie"):
        path = legacy / name
        if path.is_dir():
            import shutil

            shutil.rmtree(path)
        else:
            path.unlink()
    got = config()
    assert (got["scope"], got["workspace"]) == ("user", "old-shop")
    assert run("check").exit_code == 0
    r = run("new", "-c", "platform", "-f", "login", "--text", SECOND, "--json")
    assert data(r)["id"] == "PLAT-002"  # numbering goes on
    assert run("ticket", "show", "LOC-1").exit_code == 0
    assert run("ticket", "show", "ENG-1").exit_code == 0


def test_migrate_to_project_moves_into_dot_earsie(legacy):
    before = tree(legacy)
    r = run("migrate", "--to", "project", "--yes", "--json")
    assert r.exit_code == 0, r.stdout
    after = tree(legacy)
    assert "earsie.toml" not in after and ".earsie/earsie.toml" in after
    assert (
        after[".earsie/requirements/platform/login.md"] == before["requirements/platform/login.md"]
    )
    assert after[".earsie/ids.json"] == before[".earsie/ids.json"]
    assert after[".earsie/sources/linear/ENG-1.json"] == before[".earsie/sources/linear/ENG-1.json"]
    assert 'sources_dir = "sources"' in after[".earsie/earsie.toml"].decode()
    got = config()
    assert (got["scope"], got["layout"]) == ("project", "project")
    assert run("check").exit_code == 0
    assert data(run("new", "-c", "platform", "-f", "login", "--text", SECOND, "--json"))["id"] == (
        "PLAT-002"
    )


def test_migrate_keeps_snapshots_kept_outside_the_repository_where_they_are(app, tmp_path):
    outside = tmp_path / "snapshots"
    (app / "earsie.toml").write_text(LEGACY.replace(".earsie/sources", str(outside)))
    run("import", input=json.dumps({"identifier": "ENG-1", "title": "T", "description": "d"}))
    assert run("migrate", "--to", "user", "--yes").exit_code == 0
    _, data_dir = workspace.user_dirs()
    text = (data_dir / "workspaces" / "old-shop" / "earsie.toml").read_text()
    assert f"sources_dir = {json.dumps(str(outside))}" in text
    assert not (data_dir / "workspaces" / "old-shop" / "sources").exists()


def test_migrate_refusals(legacy, tmp_path, monkeypatch):
    assert run("migrate", "--to", "user", "--yes").exit_code == 0
    r = run("migrate", "--to", "user", "--yes", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (1, "refused")
    assert "already exists" in data(r)["error"]["message"]
    r = run("migrate", "--to", "user", "--workspace-name", "Bad Name", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage")

    (legacy / ".earsie" / "requirements").mkdir()
    r = run("migrate", "--to", "project", "--yes", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (1, "refused")
    assert (legacy / "earsie.toml").is_file()

    elsewhere = tmp_path / "new"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert run("init", "--scope", "project", "--name", "n", *COMPONENTS).exit_code == 0
    r = run("migrate", "--to", "user", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage")
    assert "old layout" in data(r)["error"]["message"]


def test_doctor_points_a_legacy_workspace_to_migrate(legacy):
    out = run("doctor").stdout
    assert "old layout" in out and "earsie migrate" in out


def test_a_binding_to_a_deleted_workspace_says_how_to_fix_it(tmp_path, monkeypatch):
    import shutil

    dirs = two_workspaces(tmp_path)
    shutil.rmtree(workspace.user_root("one"))
    monkeypatch.chdir(dirs["one"])
    r = run("list", "--json")
    message = data(r)["error"]["message"]
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "config")
    assert f"{dirs['one']} is bound to workspace 'one'" in message
    assert "earsie workspace unbind" in message


# ---------------------------------------------------------------- review of the change


def test_check_with_a_path_also_in_the_repository_checks_the_workspace(app):
    (app / "requirements").mkdir()
    (app / "requirements" / "base.txt").write_text("requests\n")  # pip's, not earsie's
    run("init", "--name", "py", *COMPONENTS)
    root = workspace.user_root("py")
    (root / "requirements" / "platform" / "login.md").write_text(
        "# Login\n\n### PLAT-001\nThe platform fast.\n\n- status: draft\n"
    )
    r = run("check", "requirements", "--json")
    assert r.exit_code == 1 and data(r)["summary"]["checked"] == 1
    r = run("check", str(app / "requirements"), "--json")  # outside the workspace
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")
    assert "outside the workspace" in data(r)["error"]["message"]


def test_names_and_paths_outside_ascii_are_written_as_valid_toml(tmp_path, monkeypatch):
    code = tmp_path / "emoji-😀"
    code.mkdir()
    assert run("init", str(code), "--name", "Café 😀", *COMPONENTS).exit_code == 0
    two_workspaces(tmp_path)
    monkeypatch.chdir(tmp_path / "one")
    assert config()["workspace"] == "one"
    monkeypatch.chdir(code)
    got = config()
    assert (got["workspace"], got["product"]["name"]) == ("caf", "Café 😀")
    assert run("workspace", "unbind").exit_code == 0


def legacy_with(app, sources_line):
    (app / "earsie.toml").write_text(
        LEGACY.replace('sources_dir = ".earsie/sources"\n', sources_line)
    )
    run("import", input=json.dumps({"identifier": "ENG-1", "title": "T", "description": "d"}))
    before = config()["sources_dir"]
    assert (Path(before) / "linear" / "ENG-1.json").is_file()
    return before


def test_migrate_to_project_finds_snapshots_kept_in_requirements(app):
    legacy_with(app, 'sources_dir = "requirements/_sources"\n')
    assert run("migrate", "--to", "project", "--yes").exit_code == 0
    after = Path(config()["sources_dir"])
    assert (after / "linear" / "ENG-1.json").is_file()
    assert after.resolve() == (app / ".earsie" / "requirements" / "_sources").resolve()


@pytest.mark.parametrize(
    "line, written",
    [
        ("", '"~/.earsie/Old Shop/sources"'),  # the old default, kept portable
        ('sources_dir = "~/snaps/old"\n', '"~/snaps/old"'),
        ('sources_dir = "../snaps"\n', '"../../snaps"'),  # relative to .earsie/ now
    ],
)
def test_migrate_to_project_keeps_outside_snapshot_paths_portable(app, monkeypatch, line, written):
    before = legacy_with(app, line)
    assert run("migrate", "--to", "project", "--yes").exit_code == 0
    text = (app / ".earsie" / "earsie.toml").read_text()
    assert f"sources_dir = {written}" in text
    assert str(Path.home()) not in text
    assert Path(config()["sources_dir"]).resolve() == Path(before).resolve()


def test_a_symlinked_data_directory_is_still_the_user_scope(tmp_path, monkeypatch):
    real = tmp_path / "real-home"
    real.mkdir()
    link = tmp_path / "home-link"
    link.symlink_to(real)
    monkeypatch.setenv("HOME", str(link))
    dirs = two_workspaces(tmp_path)
    monkeypatch.chdir(workspace.user_root("one").resolve() / "requirements")
    got = config()
    assert (got["scope"], got["workspace"]) == ("user", "one")
    assert dirs  # bound directories still work through the link
    monkeypatch.chdir(dirs["two"])
    assert config()["workspace"] == "two"


def test_parallel_binds_are_all_kept(tmp_path):
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor

    assert run("init", str(tmp_path), "--name", "py", *COMPONENTS).exit_code == 0
    cmd = [sys.executable, "-c", "from earsie.cli import app; app()"]
    folders = [tmp_path / f"d{i}" for i in range(10)]

    def bind(folder):
        folder.mkdir()
        out = subprocess.run([*cmd, "workspace", "bind", "py", str(folder)],
                             capture_output=True, text=True, timeout=120)  # fmt: skip
        assert out.returncode == 0, out.stdout + out.stderr

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(bind, folders))
    bound = set(workspace.bindings())
    assert {f.resolve() for f in folders} <= bound


@pytest.mark.parametrize("name", ["../../elsewhere", ".hidden", "Upper"])
def test_a_chosen_workspace_must_be_a_workspace_name(tmp_path, name):
    two_workspaces(tmp_path)
    r = run("--workspace", name, "config", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "config")
    assert "lower-case" in data(r)["error"]["message"]


def test_a_left_over_temporary_directory_is_not_a_workspace(tmp_path):
    two_workspaces(tmp_path)
    leftover = workspace.workspaces_dir() / ".one.tmp-123"
    (leftover / "requirements").mkdir(parents=True)
    (leftover / "earsie.toml").write_text((workspace.user_root("one") / "earsie.toml").read_text())
    assert workspace.user_workspaces() == ["one", "two"]


def test_an_interrupted_move_into_dot_earsie_can_be_finished(legacy):
    (legacy / ".earsie" / "requirements").parent.mkdir(exist_ok=True)
    (legacy / "requirements").rename(legacy / ".earsie" / "requirements")  # killed here
    r = run("check", "--json")  # not a silent pass over no requirements
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "config")
    assert "earsie migrate --to project" in data(r)["error"]["message"]
    r = run("migrate", "--to", "project", "--yes", "--json")
    assert r.exit_code == 0, r.stdout
    assert config()["layout"] == "project"
    assert data(run("list", "--json"))["groups"][0]["requirements"][0]["id"] == "PLAT-001"


# ---------------------------------------------------------------- second review


def test_a_control_character_in_a_name_is_escaped(tmp_path, monkeypatch):
    code = tmp_path / "del-\x7f-dir"
    code.mkdir()
    assert run("init", str(code), "--name", "Ac\x7fme", *COMPONENTS).exit_code == 0
    monkeypatch.chdir(code)
    assert config()["product"]["name"] == "Ac\x7fme"
    assert run("workspace", "unbind").exit_code == 0


def test_a_workspace_directory_that_is_a_symlink_is_still_the_user_scope(tmp_path, monkeypatch):
    two_workspaces(tmp_path)
    synced = tmp_path / "synced"
    (synced / ".git").mkdir(parents=True)  # e.g. a repository the user keeps workspaces in
    workspace.user_root("one").rename(synced / "real")
    workspace.user_root("one").symlink_to(synced / "real")
    monkeypatch.chdir(synced / "real")
    got = config()
    assert (got["scope"], got["workspace"]) == ("user", "one")


def test_doctor_reports_an_interrupted_move(legacy):
    (legacy / "requirements").rename(legacy / ".earsie" / "requirements")
    r = run("doctor", "--json")
    found = {c["name"]: c for c in data(r)["checks"]}
    assert r.exit_code == 1 and found["workspace"]["status"] == "fail"
    assert "earsie migrate --to project" in found["workspace"]["detail"]


def test_migrate_keeps_the_old_default_snapshot_path_of_a_name_with_spaces(app):
    (app / "earsie.toml").write_text(
        LEGACY.replace('sources_dir = ".earsie/sources"\n', "").replace('"Old Shop"', '"Acme "')
    )
    before = config()["sources_dir"]
    assert before.endswith("/Acme /sources")
    assert run("migrate", "--to", "project", "--yes").exit_code == 0
    assert config()["sources_dir"] == before
