"""Defects found by the independent review of the quality engine, each pinned by a test."""

import json

import pytest

from earsie.core.compare import compare, information_loss, prose
from earsie.core.quality import DEFAULT_WEIGHTS, DIMENSIONS, assess, detect, segment
from tests.conftest import run


def rules(text, **kw):
    return [i.rule for i in detect(segment(text), **kw)]


def live(text, **kw):
    return [(i.rule, i.evidence) for i in assess(text, **kw).issues if not i.suppressed_by]


def data(r):
    return json.loads(r.stdout)


def members_of(texts):
    return [
        (f"R{n}", assess(t, related=[(f"R{m}", u) for m, u in enumerate(texts) if m != n]))
        for n, t in enumerate(texts)
    ]


# ---------------------------------------------------------------- 1. missing behaviour


@pytest.mark.parametrize(
    "text",
    [
        "When the user submits the order.",
        "If the payment fails.",
        "Login.",
        "Order saving within 2 seconds.",
        "The export button.",
        "The settings of the user.",
        "A list of all orders.",
        "42",
        "The platform shall.",
    ],
)
def test_no_candidate_main_clause_fails_critically(text):
    a = assess(text)
    assert a.status == "fail", text
    assert [i.rule for i in a.critical] == ["missing-response"], text


@pytest.mark.parametrize(
    "text",
    [
        "Managers approve refunds over 500 EUR.",
        "The users approve refunds.",
        "Operators restart the service nightly.",
        "Clients upload documents through the portal.",
    ],
)
def test_plain_prose_with_an_unlisted_verb_is_not_critical(text):
    a = assess(text)
    assert not a.critical, text
    assert a.status == "pass", text


REALISTIC = [
    "Users can export their invoices as PDF.",
    "The system sends a confirmation email after checkout.",
    "Customers receive a receipt within 5 minutes.",
    "Each order gets a unique number.",
    "Support agents see the customer's order history.",
    "Invoices are archived for 7 years.",
    "The checkout page loads in under 2 seconds.",
    "Payment data must never be logged.",
    "Managers approve refunds over 500 EUR.",
    "Operators restart the service nightly.",
    "Clients upload documents through the portal.",
    "Admins should be able to reset passwords.",
    "As a shopper, I want to save my cart so that I can buy later.",
]


@pytest.mark.parametrize("text", REALISTIC)
def test_realistic_prose_has_no_critical_issue(text):
    assert not assess(text).critical, text


@pytest.mark.parametrize(
    "text",
    [
        "x y z",
        "Das System muss die Bestellung speichern.",
        "Le système enregistre la commande.",
        "The platform swiftly the order.",
    ],
)
def test_an_unrecognised_clause_is_a_potential_issue_not_silence(text):
    a = assess(text)
    assert not a.critical, text
    (issue,) = [i for i in a.issues if i.rule == "unrecognised-behaviour"]
    assert (issue.dimension, issue.kind, issue.severity) == ("completeness", "potential", "medium")
    assert issue.evidence and "behaviour" in issue.review


@pytest.mark.parametrize(
    "text",
    [
        "The platform is required to save the order within 2 seconds.",
        "The platform needs to save the order within 2 seconds.",
        "The users need to approve each refund within 2 days.",
        "The platform has to save the order within 2 seconds.",
        "As a buyer, I want to save the order within 2 seconds.",
        "The platform stores each order within 2 seconds.",
        "The data is accurate to 2 decimal places.",
        "The platform refunds the payment within 2 days.",
        "The service approves all refunds within 2 days.",
    ],
)
def test_obligation_markers_and_stated_behaviour_are_recognised(text):
    assert "missing-response" not in rules(text), text


def test_deleting_the_behaviour_is_a_regression(repo):
    r = run("compare", "--original", "The platform shall save the order quickly.",
            "--to-text", "When the user submits the order.", "--json")  # fmt: skip
    out = data(r)
    assert out["verdict"] == "regressed" and r.exit_code == 1
    assert "missing-response" in [i["rule"] for i in out["issues"]["introduced"]]


# ---------------------------------------------------------------- 2. critical always counts


def test_a_critical_issue_fails_even_when_no_weighted_dimension_is_assessed():
    weights = {d: 0 for d in DIMENSIONS} | {"consistency": 10}
    a = assess("The platform shall.", weights=weights)
    assert a.status == "fail" and a.score is None
    assert a.critical


def test_a_critical_issue_introduced_regresses_even_when_nothing_is_compared():
    weights = {d: 0 for d in DIMENSIONS} | {"consistency": 10}
    c = compare(assess("—", weights=weights), members_of(["The platform shall."]), weights, 70)
    assert c["verdict"] == "regressed"


def test_a_placeholder_alone_is_a_critical_failure():
    a = assess("???")
    assert a.status == "fail"
    assert [i.rule for i in a.critical] == ["placeholder"]
    assert all(i.evidence for i in a.issues)
    assert assess("...").status == "not_assessed"


def test_cli_exit_codes_follow_critical_issues(repo):
    path = repo / "earsie.toml"
    weights = "".join(f"{d} = 0\n" for d in DIMENSIONS if d != "consistency")
    path.write_text(path.read_text() + f"\n[quality.weights]\n{weights}")
    r = run("assess", "--text", "The platform shall.", "--json")
    assert r.exit_code == 1 and data(r)["summary"]["critical"] == 1
    assert data(r)["summary"]["fail"] == 1
    r = run("compare", "--original", "—", "--to-text", "The platform shall.", "--json")
    assert r.exit_code == 1 and data(r)["verdict"] == "regressed"


# ---------------------------------------------------------------- 3. pooling does not dilute


def test_distinct_defects_in_different_members_each_count():
    texts = [
        "The platform shall show the price quickly.",
        "The platform shall show the tax quickly.",
        "The platform shall show the total quickly.",
    ]
    c = compare(
        assess("The platform shall show the price."), members_of(texts), DEFAULT_WEIGHTS, 70
    )
    verif = next(d for d in c["after"]["dimensions"] if d["name"] == "verifiability")
    assert verif["score"] == 100 - 60  # 30 + 15 + 15: three defects, capped at twice


def test_distinct_non_atomic_members_each_count():
    texts = [
        "The platform shall save the order and send a receipt.",
        "The platform shall lock the account and notify the owner.",
    ]
    c = compare(assess("Orders are handled."), members_of(texts), DEFAULT_WEIGHTS, 70)
    atom = next(d for d in c["after"]["dimensions"] if d["name"] == "atomicity")
    assert atom["penalty"] == 8 + 4


def test_a_true_copy_counts_once_and_lists_both_members():
    same = "The platform shall show the price quickly."
    c = compare(assess(same), [("A", assess(same)), ("B", assess(same))], DEFAULT_WEIGHTS, 70)
    verif = next(d for d in c["after"]["dimensions"] if d["name"] == "verifiability")
    assert verif["score"] == 70
    (remaining,) = [i for i in c["issues"]["remaining"] if i["rule"] == "unmeasurable"]
    assert remaining["members"] == ["A", "B"]


def test_the_same_word_before_and_after_still_remains():
    c = compare(
        assess("The checkout must be fast."),
        members_of(["When a user pays, the platform shall confirm the payment fast."]),
        DEFAULT_WEIGHTS,
        70,
    )
    assert [i["rule"] for i in c["issues"]["remaining"]] == ["vague-term"]


# ---------------------------------------------------------------- 4. notation-only pairs

PAIRS = [
    (
        "While the device is offline, if the user saves a note, then the app shall queue the note.",
        "The app shall queue the note if the user saves a note while the device is offline.",
    ),
    (
        "Where the printer module is installed, the platform shall print a receipt.",
        "The platform shall print a receipt where the printer module is installed.",
    ),
    (
        "Where the printer module is installed, the platform shall print a receipt.",
        "The platform shall print a receipt, where the printer module is installed.",
    ),
    (
        "The platform shall save the order within 2 seconds.",
        "The platform is required to save the order within 2 seconds.",
    ),
    ("It stores the file.", "It shall store the file."),
]


def signature(text):
    a = assess(text)
    return a.to_dict()["score"], a.status, sorted((i.rule, i.evidence.lower()) for i in a.issues)


@pytest.mark.parametrize(("one", "other"), PAIRS)
def test_notation_only_pairs_score_the_same(one, other):
    assert signature(one) == signature(other)


def test_a_stated_passive_scores_as_an_obligation_does():
    one, other = assess("The file is stored."), assess("The file shall be stored.")
    assert (one.score, one.status) == (other.score, other.status)
    assert [i.rule for i in one.issues] == [i.rule for i in other.issues] == ["passive-voice"]


# ---------------------------------------------------------------- 5. list items are sentences


def test_each_list_item_is_its_own_sentence():
    text = prose("Checkout:\n- validate the cart\n- charge the card within 5 seconds\n"
                 "- send a receipt by e-mail\n- never store the CVV")  # fmt: skip
    assert len(segment(text).sentences) == 4
    assert "validate the cart" in text  # the text is not changed beyond the markers


def test_a_dropped_list_item_is_uncovered():
    original = prose(
        "Refunds:\r\n- must be issued within 5 days\r\n- must not exceed the order total"
    )
    loss, _ = information_loss(original, ["The billing app shall issue refunds within 5 days."])
    uncovered = [e["evidence"] for e in loss if e["rule"] == "uncovered-sentence"]
    assert uncovered == ["must not exceed the order total."]


# ---------------------------------------------------------------- 6. scoped suppression


def test_an_unmeasurable_word_elsewhere_does_not_hide_a_missing_threshold():
    text = ("The platform shall show a small icon next to unread messages and keep the "
            "search latency acceptable.")  # fmt: skip
    found = live(text)
    assert ("missing-threshold", "latency") in found
    assert ("unmeasurable", "small") in found


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("The response time shall be fast.", "vague-term"),
        ("The response time shall be TBD.", "placeholder"),
        ("The platform shall minimise latency.", "unverifiable-outcome"),
        ("The platform shall keep latency low.", "unmeasurable"),
    ],
)
def test_one_missing_threshold_is_counted_once(text, kept):
    found = [r for r, _ in live(text)]
    assert kept in found
    assert "missing-threshold" not in found


def test_and_or_subsumes_only_in_its_own_clause():
    found = [r for r, _ in live("The app shall email and/or text the user, then log the event "
                                "and send a receipt.")]  # fmt: skip
    assert "joined-response" in found


# ---------------------------------------------------------------- 7. as soon as


def test_as_soon_as_is_a_condition_not_a_vague_time():
    assert "unmeasurable" not in rules(
        "As soon as the payment clears, the platform shall ship the order."
    )
    assert "unmeasurable" not in rules(
        "The platform shall ship the order as soon as the payment clears."
    )
    assert segment("The platform shall ship the order as soon as the payment clears.").conditions


# ---------------------------------------------------------------- 8. sentence splitting


def test_placeholders_and_titles_do_not_end_a_sentence():
    assert rules("The platform shall respond within ??? ms.") == ["placeholder"]
    assert "multiple-sentences" not in rules("The platform shall follow Mr. Smith's workflow.")
    assert "multiple-sentences" not in rules("The platform shall page Dr. Jones within 5 minutes.")


# ---------------------------------------------------------------- 9. reported content


def test_a_modal_inside_reported_content_is_not_a_second_obligation():
    text = ("The platform shall display a message stating that the password must contain "
            "at least 12 characters.")  # fmt: skip
    assert "multiple-obligations" not in rules(text)
    assert "multiple-obligations" not in rules("The platform shall show 'You must sign in first'.")
    assert "multiple-obligations" in rules("The platform shall log it and the app must alert.")


# ---------------------------------------------------------------- 10. comma-free conflicts


def test_a_conflict_is_found_with_or_without_the_comma():
    a = "When the user signs out, the platform shall delete the session."
    for b in (
        "When the user signs out the platform shall not delete the session.",
        "When the user signs out, the platform shall not delete the session.",
        "The platform shall not delete the session when the user signs out.",
    ):
        found = [i.rule for i in assess(a, related=[("B", b)]).issues]
        assert "conflicting-response" in found, b


def test_no_comma_before_the_subject_finds_the_subject():
    s = segment("When the user signs out the platform shall delete the session.")
    assert s.conditions == ("the user signs out",)
    assert s.main == "the platform shall delete the session"


# ---------------------------------------------------------------- 11. noun and verb


def test_a_noun_and_its_verb_are_not_variant_spellings():
    a = assess("The platform shall show a sign-in page.",
               related=[("B", "The user shall be able to sign in with a passkey.")])  # fmt: skip
    assert "inconsistent-term" not in [i.rule for i in a.issues]
    a = assess("The platform shall send an e-mail to the owner.",
               related=[("B", "The platform shall send an email to the owner.")])  # fmt: skip
    assert "inconsistent-term" in [i.rule for i in a.issues]


# ---------------------------------------------------------------- 12, 13. compare relationship


def deprecated_setup():
    run(
        "ticket", "create", "local", "--title", "Refunds", "--description", "Refunds need approval."
    )
    for text in (
        "If a refund exceeds 500 EUR, then the billing app shall require manager approval.",
        "When a refund is approved, the billing app shall pay the refund within 2 days.",
    ):
        assert run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1",
                   "--text", text).exit_code == 0  # fmt: skip
    run("deprecate", "LOC-1.2")


def test_a_deprecated_requirement_named_with_to_is_flagged(repo):
    deprecated_setup()
    out = data(run("compare", "LOC-1", "--to", "LOC-1.1", "--to", "LOC-1.2", "--json"))
    assert [(t["id"], t["status"]) for t in out["relationship"]["transformed"]] == [
        ("LOC-1.1", "draft"),
        ("LOC-1.2", "deprecated"),
    ]
    assert any("LOC-1.2" in w and "deprecated" in w for w in out["warnings"])
    r = run("compare", "LOC-1", "--to", "LOC-1.2")
    assert "deprecated" in r.stderr


def test_a_deprecated_requirement_left_out_is_said(repo):
    deprecated_setup()
    out = data(run("compare", "LOC-1", "--json"))
    assert [t["id"] for t in out["relationship"]["transformed"]] == ["LOC-1.1"]
    assert any("LOC-1.2" in w for w in out["warnings"])


def test_ears_compliance_has_one_type_per_key(repo):
    out = data(run("compare", "--original", "Refunds must be fast.",
                   "--to-text", "The billing app shall refund within 2 days.",
                   "--to-text", "Refunds are paid in 2 days.", "--json"))  # fmt: skip
    assert out["ears"] == {
        "before": {"compliant": False},
        "after": {"compliant": False, "compliant_count": 1, "total": 2},
    }


# ---------------------------------------------------------------- 14. escape clause and commas


def test_an_escape_clause_between_commas_is_not_a_joined_action():
    assert rules("The platform should, if possible, retry the upload.") == ["escape-clause"]


def test_check_does_not_split_on_titles_or_placeholders_either():
    from earsie.core.ears import parse
    from earsie.core.rules import quality

    for sentence in (
        "The API shall page Dr. Jones within 5 minutes.",
        "The API shall respond within ??? ms.",
    ):
        p = parse(sentence, ["the API"])
        assert "multiple-sentences" not in [f.rule for f in quality(p)], sentence
