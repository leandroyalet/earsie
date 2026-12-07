"""Defects found reviewing the quality engine, each pinned by a test."""

import time
from pathlib import Path

import pytest

import earsie
from earsie.core.compare import information_loss
from earsie.core.quality import assess, detect, segment
from earsie.storage.requirements import parse_file
from tests.conftest import run


def rules(text, **kw):
    return [i.rule for i in detect(segment(text), **kw)]


def live(text, **kw):
    return [i.rule for i in assess(text, **kw).issues if not i.suppressed_by]


def test_a_long_text_is_assessed_in_linear_time():
    text = "The platform shall respond quickly and log it when a user signs in, if possible, etc. "
    start = time.perf_counter()
    assess(text * 1500)
    information_loss(text * 1500, [text])
    assert time.perf_counter() - start < 3


def test_a_wide_mixed_and_or_does_not_hide_a_vague_term_inside_it():
    assert {"vague-term", "mixed-and-or"} <= set(
        live("The platform shall export orders and simple invoices or receipts.")
    )


def test_a_numeric_range_is_not_a_variant_spelling():
    a = assess("The platform shall pay refunds in 1-2 days.",
               related=[("X", "The platform shall keep invoices for 12 days.")])  # fmt: skip
    assert "inconsistent-term" not in [i.rule for i in a.issues]


def test_a_modal_inside_a_trailing_clause_is_not_a_missing_response():
    assert "missing-response" not in rules("The app shall retry the upload if it can.")
    assert "missing-response" not in rules("The app shall respond as fast as it can.")
    assert "missing-response" in rules("The platform shall, when a user signs in.")
    assert "missing-response" in rules("When a user signs in, the platform shall.")


def test_a_modal_inside_a_condition_is_not_a_second_obligation():
    text = "When the user must re-authenticate, the platform shall show a prompt."
    assert "multiple-obligations" not in rules(text)
    assert "multiple-obligations" in rules("The platform shall log it and the app must alert.")


def test_text_with_no_words_is_not_assessed():
    for text in ("...", " - ", "?!"):
        a = assess(text)
        assert (a.status, a.score) == ("not_assessed", None), text


def test_as_long_as_is_a_conjunction_not_a_length():
    assert "unmeasurable" not in rules("The platform shall keep the session as long as it is used.")
    assert "unmeasurable" not in rules("The platform shall keep the session so long as it is used.")
    assert "unmeasurable" in rules("The platform shall keep long sessions.")


def test_the_former_as_an_adjective_is_not_a_reference():
    assert "undefined-reference" not in rules("The platform shall erase the former owner's data.")
    assert "undefined-reference" in rules("The platform shall prefer the latter.")
    assert "undefined-reference" in rules("The platform shall prefer the former, if both exist.")


def test_an_escape_clause_later_in_a_leading_part_keeps_the_condition():
    s = segment("If the user is an admin where applicable, then the app shall show the panel.")
    assert s.conditions == ("the user is an admin where applicable",)
    assert "escape-clause" in rules(
        "If the user is an admin where applicable, then the app shall show the panel."
    )


def test_a_numeric_range_keeps_both_numbers():
    loss, additions = information_loss(
        "Retries happen after 5-10 seconds.",
        ["When a request fails, the platform shall retry it after between 5 and 10 seconds."],
    )
    assert [e["rule"] for e in loss + additions] == []


def test_a_requirement_named_twice_in_compare_is_one_member(repo):
    run(
        "ticket", "create", "local", "--title", "Refunds", "--description", "Refunds need approval."
    )
    text = "If a refund exceeds 500 EUR, then the billing app shall require manager approval."
    run("new", "-c", "billing-app", "-f", "refunds", "--text", text)
    import json

    out = json.loads(
        run("compare", "LOC-1", "--to", "BILL-001", "--to", "bill-001", "--json").stdout
    )
    assert [t["id"] for t in out["relationship"]["transformed"]] == ["BILL-001"]
    assert out["relationship"]["type"] == "one-to-one"


def test_compare_usage_messages_say_what_is_missing(repo):
    import json

    r = run("compare", "--json")
    message = json.loads(r.stdout)["error"]["message"]
    assert "TICKET, or the original text with --original" in message and "not both" not in message
    r = run("compare", "LOC-1", "--original", "x", "--json")
    assert "not both" in json.loads(r.stdout)["error"]["message"]


OWN = Path(earsie.__file__).parents[2] / "requirements"


@pytest.mark.skipif(not OWN.is_dir(), reason="needs the repository's own requirements")
def test_this_repository_s_own_requirements_have_no_actual_issue():
    """Read only: realistic requirements written by people are not penalised
    except by heuristic (potential) warnings."""
    texts = [e.text for f in sorted(OWN.rglob("*.md")) for e in parse_file(f)[0] if e.text]
    assert len(texts) > 20
    for text in texts:
        a = assess(text)
        actual = [i.rule for i in a.issues if i.kind == "issue" and not i.suppressed_by]
        assert actual == [], text
        assert a.status == "pass", text


def test_a_quality_word_in_a_condition_needs_no_threshold():
    assert rules("If a timeout occurs, then the platform shall retry the request.") == []
    assert rules("The platform shall retry the request if a timeout occurs.") == []
    assert "missing-threshold" in rules("The platform shall have a short timeout.")


def test_never_in_a_condition_is_not_an_absolute_claim():
    assert rules("If the user never signed in, then the platform shall delete the account.") == []
    assert "absolute" in rules("The platform shall never delete an account.")


def test_an_abbreviation_with_periods_does_not_end_a_sentence():
    assert segment("The platform shall serve U.S. users.").sentences == (
        "The platform shall serve U.S. users.",
    )
    assert "multiple-sentences" not in rules("The platform shall serve U.S. users.")
    assert "multiple-sentences" in rules("The platform shall log errors. It shall alert.")
    assert "multiple-sentences" in rules("The platform shall log errors; the app shall alert.")


def test_non_ascii_text_and_terms(repo):
    import json

    path = repo / "earsie.toml"
    path.write_text(path.read_text().replace("extra = []", 'extra = ["rápido"]', 1))
    r = run("assess", "--text", "The café app shall be rápido for “guests” — always.", "--json")
    out = json.loads(r.stdout)
    issues = {(i["rule"], i["evidence"]) for i in out["requirements"][0]["issues"]}
    assert ("vague-term", "rápido") in issues and ("absolute", "always") in issues
    assert "rápido" in r.stdout  # not escaped


def test_crlf_files_and_text(repo):
    import json

    folder = repo / "requirements" / "platform"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "login.md").write_bytes(
        b"# Login\r\n\r\n### PLAT-001\r\nThe platform shall respond\r\nquickly.\r\n\r\n"
        b"- status: draft\r\n"
    )
    out = json.loads(run("assess", "PLAT-001", "--json").stdout)
    (req,) = out["requirements"]
    assert req["text"] == "The platform shall respond quickly."
    assert [i["rule"] for i in req["issues"]] == ["unmeasurable"]
    out = json.loads(
        run("assess", "--text", "The platform shall respond\r\nquickly.", "--json").stdout
    )
    assert out["requirements"][0]["text"] == "The platform shall respond quickly."
