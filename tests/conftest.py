import pytest
from typer.testing import CliRunner

from earsie.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory, monkeypatch):
    """No test may read or write the real home directory (~/.earsie, ~/.claude)."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    for var in ("LINEAR_API_KEY", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(
        app,
        [
            "init", "--name", "acme", "--sources-dir", "sources",
            "--component", "platform:PLAT:the platform",
            "--component", "billing-app:BILL:the billing app",
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    return tmp_path


def run(*args, **kw):
    return runner.invoke(app, list(args), **kw)


def publish_yes(key, *extra):
    """Publish as a person does: preview, then write with the preview's digest."""
    import json

    preview = json.loads(run("publish", key, "--json", *extra).stdout)
    return run("publish", key, "--yes", "--plan", preview.get("plan") or "none", *extra)
