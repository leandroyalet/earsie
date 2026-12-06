"""Checks across the requirements of a repo."""

import json

from tests.conftest import run


def data(result):
    return json.loads(result.stdout)


def test_a_readme_in_the_requirements_folder_is_not_a_requirements_file(repo):
    (repo / "requirements" / "README.md").write_text(
        "# About these requirements\n\n### How to write one\nUse EARS.\n"
    )
    (repo / "requirements" / "platform" / "readme.md").write_text("### Notes\nSee above.\n")
    report = data(run("check", "--json"))
    assert report["valid"] is True and report["file_problems"] == []


def test_the_same_sentence_twice_is_reported(repo):
    text = "The platform shall log each sign-in."
    run("new", "-c", "platform", "-f", "login", "--text", text)
    run("new", "-c", "platform", "-f", "audit", "--text", text.replace("sign-in", "sign-in "))
    run("new", "-c", "platform", "-f", "audit", "--text", "The platform shall log each refund.")
    report = data(run("check", "--json"))
    found = {r["id"]: [f["rule"] for f in r["findings"]] for r in report["requirements"]}
    assert found == {"PLAT-001": [], "PLAT-002": ["duplicate-requirement"], "PLAT-003": []}
    [message] = [f["message"] for r in report["requirements"] if r["id"] == "PLAT-002"
                 for f in r["findings"]]  # fmt: skip
    assert "PLAT-001" in message and "requirements/platform/login.md" in message
    run("deprecate", "PLAT-001")
    report = data(run("check", "--json"))
    assert all(f["rule"] != "duplicate-requirement" for r in report["requirements"]
               for f in r["findings"])  # fmt: skip
