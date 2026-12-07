"""earsie assess: human output, JSON contract and exit codes."""

import json

from earsie import __version__
from earsie.core.quality import DIMENSIONS, RULESET_VERSION
from tests.conftest import run

CLEAN = "When a user signs in, the platform shall record the time within 2 seconds."
POOR = "The platform shall be fast and easy, etc., if possible."


def data(r):
    return json.loads(r.stdout)


def write(repo, body):
    path = repo / "requirements" / "platform" / "login.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Login\n\n{body}")


def entry(req_id, text):
    return f"### {req_id}\n{text}\n\n- status: draft\n\n"


def test_a_clean_requirement_exits_0(repo):
    write(repo, entry("PLAT-001", CLEAN))
    r = run("assess", "--json")
    out = data(r)
    assert r.exit_code == 0 and out["success"] is True
    assert out["summary"] == {"assessed": 1, "pass": 1, "fail": 0, "not_assessed": 0,
                              "critical": 0}  # fmt: skip
    assert out["requirements"][0]["score"] == 100.0


def test_a_failing_requirement_exits_1_as_a_result_not_an_error(repo):
    write(repo, entry("PLAT-001", CLEAN) + entry("PLAT-002", POOR))
    r = run("assess", "--json")
    out = data(r)
    assert r.exit_code == 1 and out["success"] is False
    assert "error" not in out
    assert [x["status"] for x in out["requirements"]] == ["pass", "fail"]
    assert run("assess", "PLAT-001", "--json").exit_code == 0


def test_the_json_shape(repo):
    out = data(run("assess", "--text", POOR, "--json"))
    assert list(out) == ["success", "evaluator_version", "ruleset_version", "scoring", "summary",
                         "requirements"]  # fmt: skip
    assert (out["evaluator_version"], out["ruleset_version"]) == (__version__, RULESET_VERSION)
    assert list(out["scoring"]) == ["weights", "pass_score", "disabled_rules"]
    (req,) = out["requirements"]
    assert list(req) == ["id", "file", "line", "text", "status", "score", "reason", "dimensions",
                         "issues", "critical", "ears"]  # fmt: skip
    assert req["id"] is None and req["text"] == POOR
    assert [d["name"] for d in req["dimensions"]] == list(DIMENSIONS)
    assert list(req["dimensions"][0]) == ["name", "weight", "status", "score", "reason",
                                          "penalty"]  # fmt: skip
    issue = req["issues"][0]
    assert list(issue) == ["rule", "dimension", "severity", "kind", "evidence", "message",
                           "review", "penalty", "suppressed_by"]  # fmt: skip
    assert req["ears"]["compliant"] is True


def test_text_and_ids_are_usage_errors_together_and_empty_text_is_one(repo):
    write(repo, entry("PLAT-001", CLEAN))
    for args in (["--text", ""], ["--text", "  "], ["PLAT-001", "--text", CLEAN]):
        r = run("assess", *args, "--json")
        assert (r.exit_code, data(r)["error"]["code"]) == (2, "usage"), args


def test_an_unknown_id_is_not_found(repo):
    r = run("assess", "NOPE-9", "--json")
    assert (r.exit_code, data(r)["error"]["code"]) == (2, "not_found")
    r = run("assess", "NOPE-9")
    assert r.exit_code == 2 and r.stdout == "" and "NOPE-9" in r.stderr


def test_human_output(repo):
    write(repo, entry("PLAT-001", POOR))
    r = run("assess")
    assert r.exit_code == 1
    out = r.stdout
    assert "PLAT-001  fail" in out
    assert "ambiguity 38" in out
    assert "consistency n/a" in out
    assert "escape-clause" in out and "'if possible'" in out
    assert "EARS: compliant [ubiquitous]" in out
    assert "1 requirement assessed: 0 pass, 1 fail" in out


def test_human_output_marks_potential_issues_and_not_ears(repo):
    r = run("assess", "--text", "Users should always see their orders.")
    assert "(potential)" in r.stdout
    assert "EARS: not compliant" in r.stdout


def test_assess_is_read_only(repo):
    from earsie.cli import _READ_ONLY

    assert "assess" in _READ_ONLY
