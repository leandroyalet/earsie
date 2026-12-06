from pathlib import Path

import pytest
from typer.testing import CliRunner

from earsie.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory, monkeypatch):
    """No test may read or write the real home directory (~/.earsie, ~/.claude)."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    for var in ("LINEAR_API_KEY", "GITHUB_TOKEN", "GH_TOKEN", "EARSIE_WORKSPACE",
                "XDG_CONFIG_HOME", "XDG_DATA_HOME", "APPDATA", "LOCALAPPDATA"):  # fmt: skip
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(params=["user", "project"])
def repo(request, tmp_path, monkeypatch):
    """A workspace in each scope, used from tmp_path; returns the workspace's root.

    Every test that uses it runs twice: earsie must behave the same whether the
    workspace is the user's or the project's."""

    monkeypatch.chdir(tmp_path)
    result = runner.invoke(
        app,
        [
            "init", "--scope", request.param, "--name", "acme", "--sources-dir", "sources",
            "--component", "platform:PLAT:the platform",
            "--component", "billing-app:BILL:the billing app",
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    return workspace_root()


def run(*args, **kw):
    return runner.invoke(app, list(args), **kw)


def workspace_root() -> Path:
    """The root of the workspace used from the current directory."""
    import json

    return Path(json.loads(run("config", "--json").stdout)["config"]["root"])


def publish_yes(key, *extra):
    """Publish as a person does: preview, then write with the preview's digest."""
    import json

    preview = json.loads(run("publish", key, "--json", *extra).stdout)
    return run("publish", key, "--yes", "--plan", preview.get("plan") or "none", *extra)
