"""earsie.toml: rule names and policies that cannot work are refused."""

import json

import pytest

from earsie.core.rules import CONFIGURABLE_RULES
from earsie.storage import config
from tests.conftest import run

SENTENCE = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."


def set_rules(repo, lines):
    path = repo / "earsie.toml"
    path.write_text(path.read_text().replace("[rules]\n", "[rules]\n" + lines, 1))


def test_a_misspelled_rule_is_refused_with_a_suggestion(repo):
    set_rules(repo, 'vauge-term = "off"\n')
    with pytest.raises(config.ConfigError, match="unknown rule 'vauge-term'.*'vague-term'"):
        config.load(repo)
    r = run("check", "--json")
    assert (r.exit_code, json.loads(r.stdout)["error"]["code"]) == (2, "config")


def test_a_syntax_rule_cannot_be_configured(repo):
    set_rules(repo, 'ears-no-shall = "off"\n')
    with pytest.raises(config.ConfigError, match="ears-no-shall"):
        config.load(repo)


def test_every_configurable_rule_is_accepted(repo):
    set_rules(repo, "".join(f'{rule} = "error"\n' for rule in CONFIGURABLE_RULES))
    cfg = config.load(repo)
    assert set(cfg.rule_severity) == set(CONFIGURABLE_RULES)


def test_a_policy_that_can_never_be_met_is_refused(repo):
    path = repo / "earsie.toml"
    head, rest = path.read_text().split("\n[", 1)
    path.write_text(f'{head}\n[policies.odd]\nears = "none"\ngherkin = "required"\n\n[{rest}')
    with pytest.raises(config.ConfigError, match="odd.*gherkin.*ears"):
        config.load(repo)


def test_a_requirement_changed_after_approval_does_not_meet_a_policy(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "All refunds.")
    run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", SENTENCE)
    run("approve", "LOC-1.1")
    status = json.loads(run("status", "LOC-1", "--json").stdout)["tickets"][0]
    assert status["approved"] == ["LOC-1.1"]
    path = repo / "requirements/billing-app/refunds.md"
    path.write_text(path.read_text().replace("500 EUR", "5 EUR"))
    status = json.loads(run("status", "LOC-1", "--json").stdout)["tickets"][0]
    assert status["approved"] == [] and status["drafts"] == ["LOC-1.1"]
