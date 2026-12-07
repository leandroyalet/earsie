"""[quality] in earsie.toml: weights, pass score and disabled rules."""

import json
import re
from pathlib import Path

import pytest

from earsie.core.quality import DEFAULT_WEIGHTS, DIMENSIONS
from earsie.storage import config
from tests.conftest import run

BASE = '[product]\nname = "acme"\n'


def parse(extra=""):
    return config.parse(Path("/r"), BASE + extra)


def test_defaults_when_absent():
    cfg = parse()
    assert cfg.quality_weights == DEFAULT_WEIGHTS
    assert cfg.quality_pass_score == 70
    assert cfg.quality_disabled == ()


def test_a_partial_weights_table_merges_over_the_defaults():
    cfg = parse("[quality]\npass_score = 80\ndisable = ['pronoun']\n"
                "[quality.weights]\nambiguity = 40\nconsistency = 0\n")  # fmt: skip
    assert cfg.quality_weights == {**DEFAULT_WEIGHTS, "ambiguity": 40, "consistency": 0}
    assert list(cfg.quality_weights) == list(DIMENSIONS)
    assert cfg.quality_pass_score == 80
    assert cfg.quality_disabled == ("pronoun",)


def test_a_misspelled_dimension_is_refused_with_a_suggestion():
    with pytest.raises(config.ConfigError, match="'ambiguty'.*'ambiguity'"):
        parse("[quality.weights]\nambiguty = 10\n")


@pytest.mark.parametrize("value", ["-1", "2.5", "true", '"10"'])
def test_a_weight_must_be_a_whole_number_of_zero_or_more(value):
    with pytest.raises(config.ConfigError, match="whole number"):
        parse(f"[quality.weights]\nambiguity = {value}\n")


def test_at_least_one_weight_is_above_zero():
    zeros = "".join(f"{d} = 0\n" for d in DIMENSIONS)
    with pytest.raises(config.ConfigError, match="above 0"):
        parse(f"[quality.weights]\n{zeros}")


@pytest.mark.parametrize("value", ["101", "-1", "true", "70.5"])
def test_pass_score_is_0_to_100(value):
    with pytest.raises(config.ConfigError, match="pass_score"):
        parse(f"[quality]\npass_score = {value}\n")


def test_an_unknown_rule_to_disable_is_refused_with_a_suggestion():
    with pytest.raises(config.ConfigError, match="'pronon'.*'pronoun'"):
        parse("[quality]\ndisable = ['pronon']\n")


def test_an_ears_rule_cannot_be_disabled_here():
    with pytest.raises(config.ConfigError, match="ears-no-shall"):
        parse("[quality]\ndisable = ['ears-no-shall']\n")


def test_an_unknown_key_is_refused():
    with pytest.raises(config.ConfigError, match="'weight'.*'weights'"):
        parse("[quality]\nweight = 3\n")


def test_the_template_documents_the_table_and_still_loads(tmp_path):
    text = config.render("acme", "sources", [])
    assert "# [quality]" in text
    assert config.parse(tmp_path, text).quality_weights == DEFAULT_WEIGHTS
    uncommented = re.sub(r"^# (\[quality|pass_score|disable|\w+ = \d)", r"\1", text, flags=re.M)
    assert "\n[quality]\n" in uncommented
    cfg = config.parse(tmp_path, uncommented)
    assert (cfg.quality_weights, cfg.quality_pass_score) == (DEFAULT_WEIGHTS, 70)


def test_config_shows_the_quality_settings(repo):
    out = json.loads(run("config", "--json").stdout)["config"]
    assert out["quality"] == {
        "weights": DEFAULT_WEIGHTS,
        "pass_score": 70,
        "disable": [],
    }
    assert "quality" in run("config").stdout
