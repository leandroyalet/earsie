"""Regression tests for the code review of 0.2.0: one test per finding."""

import json
import re

import pytest

from earsie.core import sections
from tests.conftest import publish_yes, run
from tests.fake_github import FakeGitHub
from tests.fake_linear import FakeLinear
from tests.test_tickets import append_config

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."
REQS = [sections.render_requirements(["new"])]


def approved(key="ENG-12"):
    run("new", "-c", "billing-app", "-f", "refunds", "--source", key, "--text", SENTENCE)
    r = run("approve", f"{key}.1")
    assert r.exit_code == 0, r.output


@pytest.fixture
def github(repo, monkeypatch):
    append_config(repo, '[providers.github]\nrepos = [{ repo = "acme/billing", key = "BGH" }]\n')
    return FakeGitHub(monkeypatch)


# ---------------------------------------------------------------- managed sections


def test_text_added_after_a_published_section_is_kept_and_counted():
    added = (
        "Intro.\n\n## Requirements (EARS)\n\n1. old\n\nAdded later: refunds need an audit log.\n"
    )
    out = sections.with_sections(added, REQS)
    assert "Added later: refunds need an audit log." in out
    assert out.endswith("## Requirements (EARS)\n\n1. new\n")
    # the added line is part of the content, so it shows as a change ...
    assert sections.content_hash("T", added) != sections.content_hash("T", "Intro.\n")
    # ... and publishing does not change the hash again
    assert sections.content_hash("T", out) == sections.content_hash("T", added)


def test_publish_blocks_then_keeps_text_someone_added_under_the_section(repo, monkeypatch):
    linear = FakeLinear(monkeypatch)
    linear.add("ENG-12", "Refund approval", "Refunds over 500 EUR need a manager.\n")
    run("fetch", "ENG-12")
    approved()
    assert publish_yes("ENG-12").exit_code == 0
    issue = linear.issues["ENG-12"]
    issue["description"] += "\nAlso: refunds need an audit log.\n"
    r = publish_yes("ENG-12")
    assert r.exit_code == 1 and "changed after" in r.output  # it needs review first
    assert "audit log" in issue["description"]
    run("trace", "ENG-12.1", "--reviewed")
    assert publish_yes("ENG-12").exit_code in (0, 1)
    assert "audit log" in issue["description"]


@pytest.mark.parametrize(
    "line",
    ["```refund``` is the command.", "```", "~~~~ never closed"],
)
def test_backticks_that_are_not_a_closed_fence_do_not_hide_the_section(line):
    text = f"{line}\n\nIntro.\n\n## Requirements (EARS)\n\n1. old\n"
    out = sections.with_sections(text, REQS)
    assert out.count("## Requirements (EARS)") == 1 and "1. old" not in out
    assert sections.content_hash("T", out) == sections.content_hash("T", text)


def test_a_heading_inside_a_closed_fence_is_not_a_section():
    text = "Intro.\n\n```md\n## Requirements (EARS)\n```\n"
    assert sections.strip_sections(text).strip() == text.strip()


def test_publish_keeps_leading_indentation():
    out = sections.with_sections("    $ refund --amount 600\n\nText.", REQS)
    assert out.startswith("    $ refund --amount 600\n")


def test_tracker_escaped_list_markers_still_belong_to_the_section():
    text = "Intro.\n\n## Requirements (EARS)\n\n1\\. old\n"
    assert sections.strip_sections(text) == "Intro."


# ---------------------------------------------------------------- GitHub


@pytest.mark.parametrize("status", [400, 409, 307])
def test_a_rejected_github_write_is_an_error(github, monkeypatch, status):
    github.add("acme/billing", 1, "Refunds", "Refunds over 500 EUR need a manager.")
    run("fetch", "BGH-1")
    approved("BGH-1")
    rest = github.rest

    def refuse(method, path, body):
        if method == "PATCH":
            return status, {}, {"message": "nope"}
        return rest(method, path, body)

    monkeypatch.setattr(github, "rest", refuse)
    r = publish_yes("BGH-1")
    assert r.exit_code == 3 and f"HTTP {status}" in r.output
    assert "Updated" not in r.output


def test_a_github_create_without_an_issue_in_the_answer_is_a_clean_error(github, monkeypatch):
    monkeypatch.setattr(github, "rest", lambda m, p, b: (400, {}, {"message": "bad"}))
    r = run("ticket", "create", "github", "--repo", "acme/billing", "--title", "x", "--yes")
    assert r.exit_code == 3 and "HTTP 400" in r.output
    assert isinstance(r.exception, SystemExit)  # a message, not a traceback


def test_github_create_checks_the_parent_before_creating(github):
    r = run("ticket", "create", "github", "--repo", "acme/billing", "--title", "x",
            "--parent", "BGH-99", "--yes")  # fmt: skip
    assert r.exit_code == 3
    assert github.writes() == []  # no orphan issue that a second run would duplicate


def test_github_create_without_sub_issues_creates_nothing(github):
    github.relations = False
    github.add("acme/billing", 1, "Refunds")
    r = run("ticket", "create", "github", "--repo", "acme/billing", "--title", "x",
            "--parent", "BGH-1", "--yes")  # fmt: skip
    assert r.exit_code == 3 and "no sub-issues" in r.output
    assert github.writes() == []


def test_a_failed_read_back_says_the_write_happened(github, monkeypatch):
    github.add("acme/billing", 1, "Refunds", "Refunds over 500 EUR need a manager.")
    run("fetch", "BGH-1")
    approved("BGH-1")
    graphql = github.graphql
    calls = {"n": 0}

    def flaky(query, v):
        calls["n"] += 1
        if any(m == "PATCH" for m, _, _ in github.requests):
            return {"errors": [{"type": "NOT_FOUND", "message": "gone"}]}
        return graphql(query, v)

    monkeypatch.setattr(github, "graphql", flaky)
    r = publish_yes("BGH-1")
    assert r.exit_code == 3 and "was updated, but reading it back failed" in r.output


# ---------------------------------------------------------------- HTTP


def test_a_dropped_connection_is_a_network_error(repo, monkeypatch):
    import http.client

    from earsie.providers import http as h

    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_x")

    def drop(*a):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(h, "_send", drop)
    r = run("fetch", "ENG-1")
    assert r.exit_code == 3 and "could not reach" in r.output


def test_redirects_are_not_followed():
    import urllib.request

    from earsie.providers import http as h

    handler = next(
        x for x in h._opener.handlers if isinstance(x, urllib.request.HTTPRedirectHandler)
    )
    request = urllib.request.Request("https://api.github.com/x", headers={"Authorization": "t"})
    assert handler.redirect_request(request, None, 302, "Found", {}, "https://evil.test/") is None


# ---------------------------------------------------------------- local tickets


def test_a_hand_edited_local_ticket_blocks_publish(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    approved("LOC-1")
    path = repo / ".earsie" / "tickets" / "LOC-1.json"
    data = json.loads(path.read_text())
    data["description"] = "Only refunds under 100 EUR."
    path.write_text(json.dumps(data))
    r = publish_yes("LOC-1")
    assert r.exit_code == 1 and "changed after" in r.output
    assert json.loads(path.read_text())["description"] == "Only refunds under 100 EUR."


def test_local_create_with_a_missing_parent_creates_nothing(repo):
    r = run("ticket", "create", "local", "--title", "x", "--parent", "LOC-42")
    assert r.exit_code == 2 and "LOC-42" in r.output
    assert not (repo / ".earsie" / "tickets").exists() or not list(
        (repo / ".earsie" / "tickets").glob("*.json")
    )


def test_local_parent_links_cannot_form_a_cycle(repo):
    run("ticket", "create", "local", "--title", "A")
    run("ticket", "create", "local", "--title", "B", "--parent", "LOC-1")
    r = run("ticket", "link", "LOC-1", "--parent", "LOC-2")
    assert r.exit_code == 2 and "cannot be its child" in r.output


def test_ticket_edit_refuses_a_blank_title(repo):
    run("ticket", "create", "local", "--title", "A")
    r = run("ticket", "edit", "LOC-1", "--title", "  ")
    assert r.exit_code == 2
    assert json.loads((repo / ".earsie" / "tickets" / "LOC-1.json").read_text())["title"] == "A"


@pytest.mark.parametrize("content", ["<<<<<<< HEAD\n{", "[]", '{"identifier": "LOC-1"}'])
def test_a_broken_ticket_file_is_a_clean_error(repo, content):
    folder = repo / ".earsie" / "tickets"
    folder.mkdir(parents=True)
    (folder / "LOC-1.json").write_text(content)
    for args in (["ticket", "list"], ["status", "LOC-1"], ["publish", "LOC-1"]):
        r = run(*args)
        assert r.exit_code == 2 and "LOC-1.json cannot be read" in r.output, (args, r.output)


# ---------------------------------------------------------------- exit codes


def test_unknown_tracker_is_a_usage_error(repo):
    assert run("ticket", "create", "jira", "--title", "x").exit_code == 2
    assert run("ticket", "create", "jira", "--title", "x", "--yes").exit_code == 2
    assert run("projects", "jira").exit_code == 2


def test_editing_a_missing_local_ticket_is_a_usage_error(repo):
    assert run("ticket", "edit", "LOC-9", "--title", "x").exit_code == 2


def test_fetch_children_refuses_to_store_part_of_a_tree(repo, monkeypatch):
    from earsie.services import tickets as service

    linear = FakeLinear(monkeypatch)
    linear.add("ENG-1", "Root")
    for n in (2, 3, 4):
        linear.add(f"ENG-{n}", "Child", parent="ENG-1")
    from earsie.storage import config

    cfg = config.load(repo)
    with pytest.raises(Exception, match="more than 2 tickets"):
        service.fetch(cfg, ["ENG-1"], children=True, limit=2)
    assert not (repo / "sources" / "linear").exists()


# ---------------------------------------------------------------- requirement files


def write(repo, text, name="login"):
    path = repo / "requirements" / "platform" / f"{name}.md"
    path.write_bytes(text.encode())
    return path


ENTRY = "### PLAT-001\nThe platform shall record the sign-in time.\n"


def test_unicode_line_separators_do_not_move_the_status_line(repo):
    path = write(repo, f"# Login\n\nIntro with separators.\n\n{ENTRY}\nImportant note.\n")
    assert run("approve", "PLAT-001").exit_code == 0
    text = path.read_text()
    assert "sign-in time.\n\n- status: approved @ 59fc559\n\nImportant note." in text


def test_status_on_an_entry_with_no_sentence_goes_under_its_heading(repo):
    path = write(repo, "# Login\n\n### PLAT-001\n\n### PLAT-002\nThe platform shall log.\n")
    assert run("deprecate", "PLAT-001").exit_code == 0
    lines = path.read_text().split("\n")
    assert lines[0] == "# Login"
    assert lines[lines.index("### PLAT-001") + 2] == "- status: deprecated"


def test_headings_in_code_blocks_belong_to_the_notes(repo):
    notes = (
        "Notes:\n\n```sh\n# list sign-ins\n### Example heading\nearsie list\n```\n\nMore notes.\n"
    )
    path = write(repo, f"# Login\n\n{ENTRY}\n- status: draft\n\n{notes}")
    r = run("check", str(path))
    assert "format-id" not in r.output
    assert run("move", "PLAT-001", "-c", "billing-app", "-f", "audit").exit_code == 0
    moved = (repo / "requirements" / "billing-app" / "audit.md").read_text()
    assert notes.strip() in moved and "More notes." not in path.read_text()


def test_crlf_files_stay_crlf(repo):
    path = write(
        repo,
        f"# Login\r\n\r\n{ENTRY}\r\n- status: draft\r\n".replace("\n", "\r\n").replace(
            "\r\r", "\r"
        ),
    )
    assert run("approve", "PLAT-001").exit_code == 0
    raw = path.read_bytes()
    assert b"- status: approved @ 59fc559\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")


def test_move_only_tidies_blank_lines_where_the_entry_was(repo):
    path = write(
        repo,
        "# Login\n\n### PLAT-001\nThe platform shall log.\n\n- status: draft\n\n"
        "```\na\n\n\n\nb\n```\n\n"
        "### PLAT-002\nThe platform shall record the time.\n\n- status: draft\n",
    )
    assert run("move", "PLAT-002", "-c", "billing-app", "-f", "audit").exit_code == 0
    assert "a\n\n\n\nb" in path.read_text()


def test_a_broken_id_counter_file_is_a_clean_error(repo):
    (repo / ".earsie").mkdir(exist_ok=True)
    (repo / ".earsie" / "ids.json").write_text("{broken")
    r = run("new", "-c", "platform", "-f", "login", "--text", "The platform shall log.")
    assert r.exit_code == 2 and "ids.json is not valid JSON" in r.output


def test_a_requirement_file_that_is_not_utf8_is_a_clean_error(repo):
    (repo / "requirements" / "platform" / "bad.md").write_bytes(b"### PLAT-001\n\xff\n")
    r = run("check")
    assert r.exit_code == 2 and "not UTF-8" in r.output


# ---------------------------------------------------------------- Gherkin


def feature(repo, text):
    path = repo / "requirements" / "platform" / "login.feature"
    path.write_bytes(text.encode())
    return path


def with_requirement(repo):
    write(repo, f"# Login\n\n{ENTRY}\n- status: approved\n")


def test_approving_a_file_touches_only_tag_lines(repo):
    with_requirement(repo)
    body = (
        "@draft\nFeature: Login\n\n  @PLAT-001   @draft   @wip # remove   @draft  when reviewed\n"
        "  Scenario: Sign in\n    Given a scenario tagged    @draft   in the editor\n"
        '    """\n    tags:   @draft   @wip\n    """\n    Then it works\n'
    )
    path = feature(repo, body)
    r = run("approve", str(path))
    assert r.exit_code == 0, r.output
    text = path.read_text()
    assert text.startswith("Feature: Login\n")
    # spacing kept; @draft gone and the approval recorded before the comment
    assert re.search(
        r"^  @PLAT-001   @wip @approved-[0-9a-f]{7} # remove   @draft  when reviewed$", text, re.M
    )
    assert "Given a scenario tagged    @draft   in the editor" in text
    assert "tags:   @draft   @wip" in text


def test_approving_keeps_crlf_and_a_bom(repo):
    with_requirement(repo)
    path = feature(repo, "﻿Feature: Login\r\n  @PLAT-001 @draft\r\n  Scenario: A\r\n    Then ok\r\n")
    assert run("check", str(path)).exit_code == 0
    assert run("approve", str(path)).exit_code == 0
    raw = path.read_bytes()
    assert raw.startswith("﻿".encode())
    assert re.search(rb"  @PLAT-001 @approved-[0-9a-f]{7}\r\n  Scenario: A\r\n", raw)


def test_outline_placeholders_in_tables_and_doc_strings_and_each_examples(repo):
    from earsie.core import gherkin

    ff = gherkin.parse(
        "Feature: F\n  Scenario Outline: O\n    Given a table\n      | <name> |\n"
        '    And a doc string\n      """\n      <body>\n      """\n    Then <a> and <b>\n'
        "    Examples:\n      | a | b | name | body |\n      | 1 | 2 | x | y |\n"
        "    Examples:\n      | a | name | body |\n      | 1 | x | y |\n"
    )
    messages = [f.message for f in ff.scenarios[0].findings]
    assert messages == ["The Examples on line 13 have no column for <b>."]
    ff = gherkin.parse(
        "Feature: F\n  Scenario Outline: O\n    Given a table\n      | <name> |\n"
        "    Then <a>\n    Examples:\n      | a |\n      | 1 |\n"
    )
    assert "no column for <name>" in ff.scenarios[0].findings[0].message


def test_ticket_keys_as_tags_are_ordinary_tags(repo):
    with_requirement(repo)
    path = feature(
        repo, "Feature: L\n  @PLAT-001 @JIRA-42 @ENG-7 @draft\n  Scenario: A\n    Then ok\n"
    )
    r = run("check", str(path))
    assert r.exit_code == 0, r.output
    assert run("approve", str(path)).exit_code == 0


def test_a_derived_id_tag_that_does_not_exist_is_still_an_error(repo):
    path = feature(repo, "Feature: L\n  @ENG-7.1\n  Scenario: A\n    Then ok\n")
    assert "gherkin-unknown-requirement" in run("check", str(path)).output


def test_tags_on_examples_count(repo):
    with_requirement(repo)
    path = feature(
        repo,
        "Feature: L\n  Scenario Outline: A\n    Then <x>\n  @PLAT-001 @draft\n  Examples:\n"
        "    | x |\n    | 1 |\n",
    )
    data = json.loads(run("check", str(path), "--json").output)
    assert data["scenarios"][0]["requirements"] == ["PLAT-001"]
    assert data["scenarios"][0]["draft"] is True
    assert run("approve", str(path)).exit_code == 0
    assert "@draft" not in path.read_text()


def test_bom_and_comments_after_tags_parse(repo):
    from earsie.core import gherkin

    ff = gherkin.parse("﻿Feature: L\n  @PLAT-001 # the login one\n  Scenario: A\n    Then ok\n")
    assert ff.problems == [] and ff.scenarios[0].tags == ["@PLAT-001"]


def test_a_scenario_with_errors_does_not_count_as_coverage(repo):
    from earsie.services import scenarios
    from earsie.storage import config

    with_requirement(repo)
    feature(repo, "Feature: L\n  @PLAT-001\n  Scenario: A\n    Given only a context\n")
    assert scenarios.covered(config.load(repo)) == set()


# ---------------------------------------------------------------- earsie.toml


@pytest.mark.parametrize(
    "text",
    [
        "policies = 3",
        "policy_rules = 3",
        "policy_rules = [3]",
        'providers = "x"',
        '[providers]\nlocal = "x"',
        "[providers]\ngithub = 3",
        "[providers.github]\nrepos = [3]",
        "default_policy = []",
        "tickets = 3",
        '[tickets."X"]\npolicy = ["a"]',
        "rules = 3",
        "vague_terms = 3",
        "format = true",
        '[policies.none]\nears = "required"',
        '[policies.default]\nears = "required"',
    ],
)
def test_malformed_config_values_are_clean_errors(tmp_path, monkeypatch, text):
    monkeypatch.chdir(tmp_path)
    product = '[product]\nname = "x"\n'
    # top-level keys must come before the first table, or TOML puts them inside it
    config = product + text if text.startswith("[") else f"{text}\n{product}"
    (tmp_path / "earsie.toml").write_text(config + "\n")
    assert tomllib_ok(config)
    r = run("check")
    assert r.exit_code == 2 and isinstance(r.exception, SystemExit), (text, r.exception)
    assert "earsie.toml" in r.output
    r = run("doctor")
    assert r.exit_code == 1 and isinstance(r.exception, SystemExit), (text, r.exception)


def tomllib_ok(text):
    import tomllib

    tomllib.loads(text)
    return True


@pytest.mark.parametrize(
    "text",
    ['product = "x"', "components = 3", 'components = ["x"]'],
)
def test_malformed_top_level_tables_are_clean_errors(tmp_path, monkeypatch, text):
    monkeypatch.chdir(tmp_path)
    product = "" if text.startswith("product") else '[product]\nname = "x"\n'
    (tmp_path / "earsie.toml").write_text(f"{text}\n{product}")
    r = run("check")
    assert r.exit_code == 2 and "must be" in r.output


def test_config_that_is_not_utf8_is_a_clean_error(repo):
    (repo / "earsie.toml").write_bytes(b"\xff\xfe")
    assert run("check").exit_code == 2


def test_the_local_key_cannot_be_a_linear_team(repo):
    append_config(repo, '[providers.linear]\nteams = ["LOC"]\n')
    r = run("check")
    assert r.exit_code == 2 and "key of local tickets" in r.output


def test_add_component_never_leaves_earsie_toml_broken(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    original = (
        'components = [{ folder = "web", prefix = "WEB", subjects = ["the web"] }]\n'
        '[product]\nname = "x"\n'
    )
    (tmp_path / "earsie.toml").write_text(original)
    r = run("add-component", "mobile-app:MOB:the mobile app")
    assert r.exit_code == 2 and "Nothing was changed" in r.output
    assert (tmp_path / "earsie.toml").read_text() == original
    assert run("check").exit_code == 0


# ---------------------------------------------------------------- skill


def test_a_skill_copy_from_an_earlier_release_is_outdated_not_edited(repo):
    import subprocess

    old = subprocess.run(
        ["git", "show", "c6b63dc:src/earsie/skill/SKILL.md"],
        capture_output=True,
        text=True,
        cwd=__import__("pathlib").Path(__file__).parent,
    )
    if old.returncode != 0:
        pytest.skip("needs the earsie git history")
    folder = repo / ".claude" / "skills" / "earsie"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(old.stdout)
    r = run("install", "--project", ".")
    assert r.exit_code == 0 and "Updated" in r.output
