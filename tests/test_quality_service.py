"""services/quality.py: assessing stored requirements, with EARS reported apart."""

import pytest

from earsie.services import quality as service
from earsie.services.requirements import NotFoundError
from earsie.storage import config
from tests.conftest import run


def write(repo, folder, feature, body):
    path = repo / "requirements" / folder / f"{feature}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {feature}\n\n{body}")
    return path


def entry(req_id, text, status="draft", source=None):
    meta = f"- status: {status}\n" + (f"- source: {source}\n" if source else "")
    return f"### {req_id}\n{text}\n\n{meta}\n"


def ticket_with(*texts):
    run("ticket", "create", "local", "--title", "Refunds", "--description", "Refund rules.")
    for text in texts:
        r = run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", text)
        assert r.exit_code == 0, r.output


def by_id(results):
    return {r.id: r for r in results}


def test_the_subject_changes_ears_compliance_not_quality(repo):
    write(repo, "platform", "orders",
          entry("PLAT-001", "The platform shall store each order within 2 seconds.")
          + entry("PLAT-002", "The database shall store each order within 2 seconds."))  # fmt: skip
    cfg = config.load(repo)
    rows = by_id(service.assess_ids(cfg, ["PLAT-001"]) + service.assess_ids(cfg, ["PLAT-002"]))
    good, bad = rows["PLAT-001"], rows["PLAT-002"]
    assert good.ears["compliant"] is True and good.ears["pattern"] == "ubiquitous"
    assert bad.ears["compliant"] is False
    assert [f["rule"] for f in bad.ears["findings"]] == ["ears-subject"]
    assert good.assessment.score == bad.assessment.score
    assert [i.to_dict() for i in good.assessment.issues] == [
        i.to_dict() for i in bad.assessment.issues
    ]


def test_ears_only_rules_are_reported_under_ears(repo):
    cfg = config.load(repo)
    r = service.assess_text(cfg, "The platform shall not expose customer email addresses.")
    assert [f["rule"] for f in r.ears["findings"]] == ["negative-ubiquitous"]
    assert r.ears["compliant"] is True
    assert "negative-ubiquitous" not in [i.rule for i in r.assessment.issues]


def test_a_shared_rule_set_off_under_rules_is_skipped(repo):
    path = repo / "earsie.toml"
    path.write_text(path.read_text().replace("[rules]\n", '[rules]\nvague-term = "off"\n', 1))
    cfg = config.load(repo)
    r = service.assess_text(cfg, "The platform shall be fast.")
    assert "vague-term" not in [i.rule for i in r.assessment.issues]
    assert service.scoring_of(cfg)["disabled_rules"] == ["vague-term"]


def test_quality_disable_is_honoured(repo):
    path = repo / "earsie.toml"
    path.write_text(path.read_text() + "\n[quality]\ndisable = ['absolute']\n")
    cfg = config.load(repo)
    r = service.assess_text(cfg, "The platform shall always log errors.")
    assert r.assessment.issues == []


def test_a_ticket_key_expands_to_its_requirements_and_they_are_related(repo):
    ticket_with(
        "When a refund is approved, the billing app shall pay it within 2 days.",
        "When a refund is approved, the billing app shall pay it within 5 days.",
    )
    cfg = config.load(repo)
    rows = service.assess_ids(cfg, ["loc-1"])
    assert [r.id for r in rows] == ["LOC-1.1", "LOC-1.2"]
    for r in rows:
        d = r.assessment.dimension("consistency")
        assert d.status != "not_assessed"
        assert "conflicting-value" in [i.rule for i in r.assessment.issues]


def test_requirements_in_one_feature_file_are_related_and_others_are_not(repo):
    write(
        repo,
        "platform",
        "login",
        entry("PLAT-001", "The platform shall log each sign-in.")
        + entry("PLAT-002", "The platform shall lock an account after 5 failed sign in attempts."),
    )
    write(repo, "platform", "export", entry("PLAT-003", "The platform shall export orders as CSV."))
    cfg = config.load(repo)
    rows = by_id(service.assess_ids(cfg, []))
    assert "inconsistent-term" in [i.rule for i in rows["PLAT-001"].assessment.issues]
    alone = rows["PLAT-003"].assessment.dimension("consistency")
    assert alone.status == "not_assessed"


def test_all_skips_deprecated_but_an_id_names_it(repo):
    write(repo, "platform", "login",
          entry("PLAT-001", "The platform shall log each sign-in.")
          + entry("PLAT-002", "The platform shall not log sign-ins.", "deprecated"))  # fmt: skip
    cfg = config.load(repo)
    assert [r.id for r in service.assess_ids(cfg, [])] == ["PLAT-001"]
    only = service.assess_ids(cfg, ["PLAT-002"])
    assert [r.id for r in only] == ["PLAT-002"]
    # a deprecated requirement is no one's related requirement
    assert only[0].assessment.dimension("consistency").status == "pass"


def test_an_unknown_id_is_not_found(repo):
    with pytest.raises(NotFoundError):
        service.assess_ids(config.load(repo), ["NOPE-9"])
    with pytest.raises(NotFoundError):
        service.assess_ids(config.load(repo), ["not an id"])


def test_an_entry_with_no_sentence_is_not_assessed(repo):
    write(repo, "platform", "login", "### PLAT-001\n- status: draft\n")
    (r,) = service.assess_ids(config.load(repo), [])
    assert (r.assessment.status, r.assessment.score) == ("not_assessed", None)
    assert r.ears["compliant"] is None


def test_the_result_shape(repo):
    write(repo, "platform", "login", entry("PLAT-001", "The platform shall log each sign-in."))
    (r,) = service.assess_ids(config.load(repo), ["PLAT-001"])
    d = r.to_dict()
    assert list(d) == ["id", "file", "line", "text", "status", "score", "reason", "dimensions",
                       "issues", "critical", "ears"]  # fmt: skip
    assert (d["file"], d["line"]) == ("requirements/platform/login.md", 3)
    assert list(d["ears"]) == ["compliant", "pattern", "findings"]
