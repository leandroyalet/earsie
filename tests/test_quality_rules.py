"""Each quality rule: what it detects, what it must not, and its kind and severity."""

from earsie.core.quality import detect, segment


def found(text, **kw):
    """(rule, evidence) for each raw issue, before de-duplication."""
    return [(i.rule, i.evidence) for i in detect(segment(text), **kw)]


def rules(text, **kw):
    return [r for r, _ in found(text, **kw)]


def one(text, rule, **kw):
    hits = [i for i in detect(segment(text), **kw) if i.rule == rule]
    assert len(hits) == 1, hits
    return hits[0]


# ---------------------------------------------------------------- ambiguity


def test_vague_term():
    issue = one("The system must be user-friendly.", "vague-term")
    assert (issue.evidence, issue.kind, issue.severity) == ("user-friendly", "issue", "medium")
    assert issue.dimension == "ambiguity"
    assert "user-friendly" in issue.message


def test_each_vague_term_is_its_own_issue_and_repeats_are_not():
    assert found("The app shall be fast, easy and fast.") == [
        ("vague-term", "fast"),
        ("vague-term", "easy"),
    ]


def test_escape_clause_is_high():
    issue = one("The platform shall encrypt backups where feasible.", "escape-clause")
    assert (issue.evidence, issue.severity) == ("where feasible", "high")


def test_and_or_is_its_own_rule_not_a_joined_response():
    assert "and-or" in rules("The platform shall email and/or text the user.")
    assert "joined-response" not in rules("The platform shall email and/or text the user.")
    assert "mixed-and-or" not in rules("The platform shall email and/or text the user.")


def test_unmeasurable_needs_no_digit_in_the_statement():
    issue = one("The platform shall respond quickly.", "unmeasurable")
    assert (issue.evidence, issue.dimension, issue.severity) == ("quickly", "verifiability", "high")
    assert rules("The platform shall respond quickly, within 200 ms.") == []


def test_unverifiable_outcome():
    issue = one("The platform shall optimize memory use.", "unverifiable-outcome")
    assert (issue.evidence, issue.severity) == ("optimize", "medium")
    assert rules("The platform shall minimise memory use to under 200 MB.") == []
    assert "unverifiable-outcome" in rules("The team will try to reduce errors.")


def test_unverifiable_outcome_ignores_adjectives_and_the_subject():
    assert rules("The platform shall offer an enhanced search mode.") == []
    assert rules("The optimizer shall log every plan.") == []


def test_missing_threshold_is_potential():
    issue = one("The response time shall be good.", "missing-threshold")
    assert (issue.kind, issue.severity, issue.evidence) == ("potential", "medium", "response time")
    assert rules("The response time shall be under 2 s.") == []
    assert "missing-threshold" in rules("The platform shall be scalable.")


def test_absolute_is_potential_low():
    issue = one("The platform shall always encrypt backups.", "absolute")
    assert (issue.kind, issue.severity) == ("potential", "low")


def test_numbers_are_not_vague_or_unmeasurable():
    assert rules("The platform shall sign users in with a short code of 6 digits.") == []


def test_vague_terms_configuration_is_honoured():
    assert rules("The platform shall offer a simple export.", vague_ignore=["simple"]) == []
    assert rules("The platform shall offer a snappy export.", vague_extra=["snappy"]) == [
        "vague-term"
    ]


def test_pronoun_after_the_modal_is_potential_low():
    issue = one("When a file is uploaded, the platform shall scan it.", "pronoun")
    assert (issue.evidence, issue.kind, issue.severity) == ("it", "potential", "low")


def test_pronoun_in_a_trailing_condition_is_not_after_the_modal():
    assert "pronoun" not in rules("The platform shall scan each file when it is uploaded.")


def test_mixed_and_or():
    issue = one("The platform shall export orders and invoices or receipts.", "mixed-and-or")
    assert (issue.kind, issue.severity) == ("potential", "low")
    assert "mixed-and-or" not in rules(
        "The platform shall export orders and invoices, or receipts."
    )


# ---------------------------------------------------------------- completeness


def test_missing_response_is_critical():
    issue = one("The platform shall.", "missing-response")
    assert (issue.evidence, issue.severity, issue.dimension) == (
        "shall",
        "critical",
        "completeness",
    )


def test_placeholder_is_critical():
    issue = one("The session timeout is TBD.", "placeholder")
    assert (issue.evidence, issue.severity) == ("TBD", "critical")
    assert "placeholder" in rules("The limit is to be determined.")
    assert "placeholder" in rules("The platform shall keep logs for ??? days.")
    assert "placeholder" not in rules("The platform shall show a todo list.")


def test_missing_actor():
    issue = one("Shall log errors.", "missing-actor")
    assert (issue.evidence, issue.severity) == ("Shall", "high")
    assert "missing-actor" in rules("Send a receipt to the customer.")
    assert "missing-actor" not in rules("The platform shall log errors.")


def test_passive_voice_without_an_actor_is_potential():
    issue = one(
        "When a payment fails, the platform shall ensure the failure is logged.", "passive-voice"
    )
    assert (issue.evidence, issue.kind, issue.severity) == ("is logged", "potential", "medium")
    assert rules("The platform shall ensure each refund is approved by a manager.") == []


def test_undefined_reference():
    issue = one("The platform shall export the fields as described above.", "undefined-reference")
    assert issue.kind == "potential"
    assert "undefined-reference" in rules("The platform shall store the latter.")


# ---------------------------------------------------------------- atomicity


def test_multiple_sentences():
    issue = one("The platform shall log errors. It shall alert the admin.", "multiple-sentences")
    assert (issue.evidence, issue.severity, issue.dimension) == (
        "It shall alert the admin.",
        "high",
        "atomicity",
    )
    assert "multiple-sentences" not in rules("The platform shall accept, e.g. PDF files.")


def test_multiple_obligations_across_modals():
    issue = one(
        "The platform shall log the error and the app must notify the admin.",
        "multiple-obligations",
    )
    assert issue.evidence == "must"
    assert "multiple-obligations" not in rules("The platform shall log the error.")


def test_joined_response_on_the_predicate_only():
    issue = one("The platform shall save the order and send a receipt.", "joined-response")
    assert (issue.evidence, issue.kind) == ("and send", "potential")
    assert "joined-response" not in rules("The platform shall print the summary and report.")


# ---------------------------------------------------------------- understandability


def sentence_of(n):
    return "The platform shall " + " ".join(["record"] + ["data"] * (n - 4)) + "."


def test_long_sentence():
    assert len(sentence_of(45).split()) == 45
    issue = one(sentence_of(45), "long-sentence")
    assert (issue.kind, issue.severity) == ("issue", "medium")
    assert "45 words" in issue.message
    issue = one(sentence_of(32), "long-sentence")
    assert (issue.kind, issue.severity) == ("potential", "low")
    assert "long-sentence" not in rules(sentence_of(30))
    assert "long-sentence" not in rules(sentence_of(20))


def test_too_many_conditions():
    text = (
        "While the vault is sealed, when a request arrives and the token is stale, "
        "if the user is remote, then the platform shall reject the request."
    )
    issue = one(text, "too-many-conditions")
    assert "4 conditions" in issue.message
    assert "too-many-conditions" not in rules(
        "While the vault is sealed, when a request arrives, the platform shall log it."
    )


def test_nested_conditions():
    issue = one("The app shall sync a note when a note that was saved while offline is opened.",
                "nested-conditions")  # fmt: skip
    assert (issue.evidence, issue.kind) == ("while", "potential")
    assert "nested-conditions" not in rules(  # a chain of conditions, not nested ones
        "The platform shall log the event when a user signs in if the session is new."
    )
    assert "nested-conditions" not in rules(
        "When an error occurs during upload, the platform shall retry the upload."
    )


def test_wordy_phrase():
    issue = one("The platform shall hash passwords in order to protect them.", "wordy-phrase")
    assert (issue.kind, issue.severity) == ("potential", "low")


def test_the_paper_examples_have_no_actual_issue():
    from tests.test_ears import PAPER

    for text, _ in PAPER:
        actual = [i.rule for i in detect(segment(text)) if i.kind == "issue"]
        assert actual == [], text


def test_empty_text_has_no_issue():
    assert found("") == []
    assert found("   ") == []


# ---------------------------------------------------------------- refinements


def test_an_escape_clause_is_not_a_condition():
    s = segment("Refunds should be processed quickly if possible.")
    assert s.conditions == ()
    assert "if possible" in s.predicate


def test_a_number_far_from_an_unmeasurable_word_does_not_excuse_it():
    assert "unmeasurable" in rules("Refunds over 500 EUR should be processed quickly.")
    assert "unmeasurable" not in rules("The platform shall respond quickly, within 200 ms.")
    assert "unmeasurable" not in rules("The platform shall play 2 short beeps.")
    assert "unmeasurable" not in rules("The platform shall reject large files of over 20 MB.")


def test_a_number_in_another_sentence_does_not_set_a_threshold():
    text = "The platform shall keep 3 replicas. The latency shall be acceptable."
    assert "missing-threshold" in rules(text)
