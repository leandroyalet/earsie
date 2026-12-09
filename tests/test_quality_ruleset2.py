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
        ("The field shall show 'TBD' until a price is set.", "placeholder"),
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
