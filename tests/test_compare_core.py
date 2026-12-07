"""core/compare.py: before/after, one-to-one and one-to-many."""

from earsie.core.compare import compare, information_loss
from earsie.core.quality import DEFAULT_WEIGHTS, assess

W, P = DEFAULT_WEIGHTS, 70

ORIGINAL = "Refunds over 500 EUR should be processed quickly if possible."
REWRITTEN = (
    "If a refund exceeds 500 EUR, then the billing app shall require manager approval "
    "within 2 days."
)


def run(original, *texts):
    members = [(f"R{n}", assess(t, related=[(f"R{m}", u) for m, u in enumerate(texts) if m != n]))
               for n, t in enumerate(texts)]  # fmt: skip
    return compare(assess(original), members, W, P)


def rules(entries):
    return [e["rule"] for e in entries]


def test_one_to_one_improvement():
    c = run(ORIGINAL, REWRITTEN)
    resolved = rules(c["issues"]["resolved"])
    assert "unmeasurable" in resolved and "escape-clause" in resolved
    assert c["issues"]["introduced"] == []
    assert c["score"]["delta"] > 0
    assert c["verdict"] == "improved"
    loss = c["structural"]["information_loss"]
    assert "lost-number" not in rules(loss)
    assert [a["evidence"] for a in c["structural"]["additions"]] == ["2"]


def test_one_to_one_pooled_score_is_the_member_score():
    member = assess(REWRITTEN)
    c = compare(assess(ORIGINAL), [("R0", member)], W, P)
    assert c["after"]["score"] == member.to_dict()["score"]
    assert c["after"]["aggregation"] == "pooled-issues"
    joined = "The platform shall save the order and send a receipt, then log the total."
    member = assess(joined)
    assert compare(assess(ORIGINAL), [("R0", member)], W, P)["after"]["dimensions"] == [
        d.to_dict() for d in member.dimensions
    ]


def test_a_dropped_number_and_name_are_lost():
    c = run(ORIGINAL, "If a refund is large, then the billing app shall require manager approval.")
    loss = {(e["rule"], e["evidence"]) for e in c["structural"]["information_loss"]}
    assert ("lost-number", "500") in loss
    assert ("lost-entity", "EUR") in loss


def test_a_dropped_negation_is_flagged():
    c = run("The platform must not expose customer emails.",
            "The platform shall expose customer emails to admins.")  # fmt: skip
    assert "lost-negation" in rules(c["structural"]["information_loss"])
    c = run("The platform must not expose customer emails.",
            "The platform shall never expose customer emails.")  # fmt: skip
    assert "lost-negation" not in rules(c["structural"]["information_loss"])


def test_a_dropped_condition_is_flagged():
    c = run("When a payment fails, the platform must alert the operator.",
            "The platform shall alert the operator.")  # fmt: skip
    (loss,) = c["structural"]["information_loss"]
    assert loss["rule"] == "lost-condition"
    assert "a payment fails" in loss["evidence"]


def test_one_to_many_counts_each_occurrence_of_a_defect():
    original = "The checkout must be fast and log every order."
    members = [
        "When a user pays, the platform shall confirm the payment fast.",
        "When a user pays, the platform shall show the receipt fast.",
        "When a user pays, the platform shall log the order within 1 second.",
    ]
    c = run(original, *members)
    (fast,) = [i for i in c["issues"]["remaining"] if i["rule"] == "vague-term"]
    assert fast["members"] == ["R0", "R1"]
    after = {d["name"]: d["after"] for d in c["dimensions"]}
    assert after["ambiguity"] == 100 - 16 - 8  # 'fast' in two different sentences
    m = c["after"]["members"]
    assert m["min"] <= m["mean"]
    assert m["lowest"] in ("R0", "R1", "R2")


def test_a_new_defect_is_introduced_and_a_lower_score_regresses():
    original = "When a user signs in, the platform shall record the time within 2 seconds."
    c = run(original, "When a user signs in, the platform shall record the time in a simple way "
                      "within 2 seconds.")  # fmt: skip
    (new,) = c["issues"]["introduced"]
    assert (new["rule"], new["evidence"], new["members"]) == ("vague-term", "simple", ["R0"])
    assert c["score"]["delta"] < 0
    assert c["verdict"] == "regressed"


def test_an_introduced_critical_issue_regresses_even_if_the_score_rises():
    original = "Refunds should be fast, easy, simple and quick, if possible, as appropriate."
    c = run(original, "The billing app shall refund within 2 days.", "The billing app shall.")
    assert "missing-response" in rules(c["issues"]["introduced"])
    assert c["verdict"] == "regressed"


def test_an_original_sentence_with_no_counterpart_is_uncovered():
    c = run("The platform shall export invoices. Auditors receive monthly ledger summaries.",
            "The platform shall export each invoice as PDF within 1 hour.")  # fmt: skip
    (loss,) = [e for e in c["structural"]["information_loss"] if e["rule"] == "uncovered-sentence"]
    assert loss["evidence"].startswith("Auditors receive")
    assert loss["confidence"] == "low"


def test_consistency_is_left_out_when_one_side_cannot_assess_it():
    c = run(ORIGINAL, REWRITTEN)
    assert "consistency" not in c["compared_dimensions"]
    (excluded,) = c["excluded_dimensions"]
    assert excluded["name"] == "consistency" and excluded["reason"]
    c = run(ORIGINAL, REWRITTEN, "The billing app shall log each refund.")
    assert "consistency" not in c["compared_dimensions"]
    assert "before" in c["excluded_dimensions"][0]["reason"]
    assert next(d for d in c["after"]["dimensions"] if d["name"] == "consistency")["score"] == 100


def test_semantic_equivalence_is_never_claimed():
    for c in (run(ORIGINAL, REWRITTEN), run(ORIGINAL, ORIGINAL)):
        assert c["semantic_equivalence"]["status"] == "not_assessed"
        assert c["semantic_equivalence"]["reason"]


def test_the_same_text_is_unchanged():
    c = run(ORIGINAL, ORIGINAL)
    assert c["verdict"] == "unchanged"
    assert c["score"]["delta"] == 0.0
    assert c["issues"]["resolved"] == [] and c["issues"]["introduced"] == []


def test_a_conflict_between_members_is_one_introduced_issue():
    c = run("The platform must handle secrets safely.",
            "While the vault is sealed, the platform shall serve secrets.",
            "While the vault is sealed, the platform shall not serve secrets.")  # fmt: skip
    conflicts = [i for i in c["issues"]["introduced"] if i["rule"] == "conflicting-response"]
    assert len(conflicts) == 1
    assert conflicts[0]["members"] == ["R0", "R1"]
    assert c["verdict"] == "regressed"


def test_information_loss_handles_formats_and_case():
    loss, additions = information_loss(
        'Uploads over 1,000 files go to the "Archive" bucket via S3_SYNC on iOS.',
        ["When an upload has more than 1000 files, the platform shall send it to the archive "
         "bucket via s3_sync on IOS."],
    )  # fmt: skip
    assert loss == []
    assert additions == []


def test_an_issue_that_was_there_but_not_counted_is_not_introduced():
    c = run("The platform shall log errors. The app must notify the admin.",
            "The platform shall log errors and the app must notify the admin.")  # fmt: skip
    assert "multiple-obligations" in rules(c["issues"]["remaining"])
    assert "multiple-obligations" not in rules(c["issues"]["introduced"])
    assert "multiple-sentences" in rules(c["issues"]["resolved"])
