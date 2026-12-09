"""Ruleset 2: defects the labelled corpus found in ruleset 1 (tests/corpus/REPORT.md).

The examples here are new, not taken from the corpus, so that the corpus stays a
held-out measure of the rules rather than a list they were tuned to."""

import pytest

from earsie.core.quality import FAIL, assess


def rules(text: str, **kw) -> set[str]:
    return {i.rule for i in assess(text, **kw).issues}


# ---------------------------------------------------------------- imperatives


@pytest.mark.parametrize(
    "text",
    [
        "Archive the order after 30 days.",
        "Restart the service if the health check fails.",
        "Purge each expired token at midnight.",
        "When the battery is low, dim the screen.",
        "Sign in with the company account.",
        "Back up the database every night.",
        "Log out after 15 minutes of inactivity.",
    ],
)
def test_an_imperative_with_a_verb_outside_the_list_has_no_actor_but_a_behaviour(text):
    found = rules(text)
    assert "missing-actor" in found
    assert "missing-response" not in found
    assert not assess(text).critical


@pytest.mark.parametrize(
    "text",
    [
        "Orders the customer placed yesterday.",  # a plural noun, not an imperative
        "Then the node reboots.",
        "Also the cache.",
        "Running the job nightly.",
    ],
)
def test_a_fragment_that_starts_like_an_imperative_is_not_one(text):
    assert "missing-actor" not in rules(text)


@pytest.mark.parametrize("text", ["Login.", "The export button.", "Daily backups."])
def test_a_noun_phrase_still_certainly_states_no_behaviour(text):
    a = assess(text)
    assert "missing-response" in {i.rule for i in a.issues}
    assert a.status == FAIL


# ---------------------------------------------------------------- quoted text


@pytest.mark.parametrize(
    "text, rule",
    [
        ("The app shall show 'Upload failed. Try again.' when an upload fails.",
         "multiple-sentences"),
        ('While offline, the banner shall read "Retry if possible".', "escape-clause"),
        ("The checkout shall label express orders 'fast delivery'.", "vague-term"),
        ("The form shall show the hint “Use letters and/or digits”.", "and-or"),
        ("The tooltip shall say 'Saving may take a while'.", "multiple-obligations"),
    ],
)  # fmt: skip
def test_quoted_text_is_content_not_the_requirements_own_wording(text, rule):
    assert rule not in rules(text)


def test_text_outside_the_quotation_is_still_assessed():
    found = rules("The app shall quickly show 'Saved' if possible. It shall log it.")
    assert {"unmeasurable", "escape-clause", "multiple-sentences"} <= found


@pytest.mark.parametrize(
    "text",
    [
        '"The app shall respond quickly if possible."',
        "'The app shall respond quickly if possible.'",
    ],
)
def test_a_requirement_written_entirely_in_quotes_is_assessed(text):
    assert {"unmeasurable", "escape-clause"} <= rules(text)


def test_an_apostrophe_is_no_quotation():
    found = rules("The app shall show the user's orders quickly and the shop's 'Track' link.")
    assert "unmeasurable" in found


# ---------------------------------------------------------------- defined vague terms


@pytest.mark.parametrize(
    "text",
    [
        "The page shall load fast, meaning within 2 seconds.",
        "The page shall load fast (under 2 seconds).",
        "The page shall load fast, i.e. within 2 seconds on 4G.",
        "The page shall load fast, that is, in less than 800 ms.",
        "The page shall load fast, defined as a p95 below 2 s.",
    ],
)
def test_a_vague_term_defined_by_a_number_in_the_text_is_not_vague(text):
    assert "vague-term" not in rules(text)


@pytest.mark.parametrize(
    "text",
    [
        "The page shall load fast for 5 users.",  # a number, but no definition
        "The UI shall be user-friendly, meaning easy to learn.",  # a definition, no number
        "The page shall load fast, and the report shall list 3 items.",
    ],
)
def test_a_vague_term_with_no_definition_by_a_number_is_still_vague(text):
    assert "vague-term" in rules(text)


# ---------------------------------------------------------------- review of ruleset 2


@pytest.mark.parametrize(
    "text",
    [
        'The app shall display the error message "TBD" when the upload fails.',
        "The app shall show the label '???' on the button.",
    ],
)
def test_a_quoted_placeholder_is_still_missing_content(text):
    a = assess(text)
    assert "placeholder" in {i.rule for i in a.issues}
    assert a.critical


@pytest.mark.parametrize(
    "text",
    [
        "Between the two nodes.",
        "Through the API only.",
        "However the export.",
        "Always the latest version.",
        "Without the password.",
        "Until the end of the month.",
    ],
)
def test_a_fragment_that_starts_with_a_preposition_or_adverb_is_no_imperative(text):
    found = rules(text)
    assert "missing-actor" not in found
    assert "missing-response" in found


@pytest.mark.parametrize(
    "text",
    ["Supply the receipt.", "Embed the video.", "Bring the report to the manager.",
     "Focus the search field.", "Apply the discount."],
)  # fmt: skip
def test_a_bare_verb_with_a_noun_like_ending_is_an_imperative(text):
    found = rules(text)
    assert "missing-actor" in found
    assert not assess(text).critical


@pytest.mark.parametrize(
    "text",
    [
        "The page shall be user-friendly (see REQ-12).",
        "The page shall be user-friendly (WCAG 2.1 is out of scope).",
        "The report shall be user-friendly: section 4 lists the layout.",
        "The UI shall be fast - REQ-3 explains why.",
    ],
)
def test_a_number_that_is_no_measurement_does_not_define_a_vague_term(text):
    assert "vague-term" in rules(text)


def test_a_measurement_with_a_unit_and_no_comparator_defines_a_vague_term():
    assert "vague-term" not in rules("The page shall load fast (2 seconds on 4G).")


def test_an_inch_mark_opens_no_quotation():
    found = rules('The 5" screen shall be supported. The 7" screen shall be user-friendly.')
    assert {"multiple-sentences", "vague-term"} <= found


def test_a_quotation_may_end_with_a_digit():
    assert "vague-term" not in rules('The app shall show "fast lane 5" on express orders.')
