import pytest
from typer.testing import CliRunner

from earsie.cli import app

runner = CliRunner()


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
