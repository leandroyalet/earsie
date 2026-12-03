import pytest

from earsie.core.ears import build, parse

SUBJECTS = ["the control system", "the engine control system", "the platform", "the billing app"]

# Example requirements quoted from the EARS paper (Mavin, Wilkinson, Harwood and Novak,
# "Easy Approach to Requirements Syntax (EARS)", RE'09), sections 4.2 to 4.7.
PAPER = [
    ("The control system shall prevent engine overspeed.", "ubiquitous"),
    (
        "When continuous ignition is commanded by the aircraft, the control system "
        "shall switch on continuous ignition.",
        "event-driven",
    ),
    (
        "If the computed airspeed fault flag is set, then the control system shall "
        "use modelled airspeed.",
        "unwanted-behaviour",
    ),
    (
        "While the aircraft is in-flight, the control system shall maintain engine "
        "fuel flow above XXlbs/sec.",
        "state-driven",
    ),
    (
        "During thrust reverser door translation, the control system shall limit thrust "
        "to minimum idle.",
        "state-driven",
    ),
    (
        "Where the control system includes an overspeed protection function, the control "
        "system shall test the availability of the overspeed protection function prior to "
        "aircraft dispatch.",
        "optional-feature",
    ),
    (
        "While the aircraft is on-ground, when reverse thrust is commanded, the control "
        "system shall enable deployment of the thrust reverser.",
        "complex",
    ),
    (
        "While the aircraft is in-flight, if reverse thrust is commanded, then the "
        "control system shall inhibit thrust reverser deployment.",
        "complex",
    ),
    (
        "When selecting idle setting, if aircraft data is unavailable, then the control "
        "system shall select Approach Idle.",
        "complex",
    ),
]

# Interpreted requirements from Table 1 of the paper, with the quality rules they trigger.
PAPER_TABLE = [
    (
        "The Engine Control System shall not cause unacceptable thrust or power oscillations.",
        "ubiquitous",
        ["negative-ubiquitous"],
    ),
    (
        "When the Engine Control System changes operational mode, the Engine Control System "
        "shall maintain the engine within approved operational limits.",
        "event-driven",
        [],
    ),
    (
        "If a single Failure leads to deficient Aircraft-Supplied Data, then the Engine "
        "Control System shall not cause a Hazardous Engine Effect.",
        "unwanted-behaviour",
        [],
    ),
    (
        "While in a Full-Up Configuration, the Engine Control System shall be Essentially "
        "Single Fault Tolerant with respect to LOTC/LOPC event.",
        "state-driven",
        [],
    ),
]


@pytest.mark.parametrize(("text", "pattern"), PAPER)
def test_paper_examples_conform(text, pattern):
    p = parse(text, SUBJECTS)
    assert p.findings == []
    assert p.pattern == pattern
    assert p.subject.lower() == "the control system"


@pytest.mark.parametrize(("text", "pattern", "_quality"), PAPER_TABLE)
def test_paper_table_conforms(text, pattern, _quality):
    p = parse(text, SUBJECTS)
    assert p.findings == []
    assert p.pattern == pattern
    assert p.subject.lower() == "the engine control system"


def test_during_is_an_alias_of_while():
    p = parse("During start-up, when a fault occurs, the platform shall stop.", SUBJECTS)
    assert p.findings == []
    assert [k for k, _ in p.clauses] == ["while", "when"]
    both = parse("While idle, during start-up, the platform shall stop.", SUBJECTS)
    assert [f.rule for f in both.findings] == ["ears-clause-order"]


def rules(text):
    return [f.rule for f in parse(text, SUBJECTS).findings]


def test_all_four_clauses_in_order():
    p = parse(
        "Where a card reader is fitted, while the till is open, when a card is inserted, "
        "if the card is expired, then the billing app shall reject the card.",
        SUBJECTS,
    )
    assert p.findings == []
    assert [k for k, _ in p.clauses] == ["where", "while", "when", "if"]
    assert p.clauses[3][1] == "the card is expired"
    assert p.response == "reject the card"


def test_conditions_joined_by_and_and_inner_commas():
    p = parse(
        "When the user selects red, green, or blue and confirms, the platform shall save it.",
        SUBJECTS,
    )
    assert p.findings == []
    assert p.pattern == "event-driven"


def test_no_shall_names_the_other_modal():
    p = parse("The platform must log every request.", SUBJECTS)
    assert [f.rule for f in p.findings] == ["ears-no-shall"]
    assert "'must'" in p.findings[0].message


def test_unknown_subject_suggests_closest():
    p = parse("When a user logs in, the plaform shall record the time.", SUBJECTS)
    assert [f.rule for f in p.findings] == ["ears-subject"]
    assert "'the platform'" in p.findings[0].message
    assert p.pattern == "event-driven"


def test_undeclared_subject_with_no_near_match():
    assert rules("The database shall store orders.") == ["ears-subject"]


def test_subject_must_match_on_a_word_boundary():
    assert rules("Bathe platform shall store orders.") == ["ears-subject"]


def test_clause_order():
    assert rules("When a card is inserted, while the till is open, the platform shall beep.") == [
        "ears-clause-order"
    ]


def test_repeated_keyword():
    assert rules("When A happens, when B happens, the platform shall beep.") == [
        "ears-clause-order"
    ]


def test_if_requires_then():
    assert rules("If the card is expired, the platform shall reject the card.") == ["ears-if-then"]


def test_then_without_if():
    assert rules("When the card is expired, then the platform shall reject the card.") == [
        "ears-if-then"
    ]


def test_text_before_subject_must_be_a_clause():
    assert rules("After login, the platform shall show the dashboard.") == ["ears-clause"]


def test_empty_response():
    assert rules("The platform shall.") == ["ears-empty-response"]


def test_build_orders_clauses_and_round_trips():
    sentence = build(
        "the platform",
        "lock the account",
        [("if", "the password is wrong 3 times"), ("while", "the user is signed out")],
    )
    assert sentence == (
        "While the user is signed out, if the password is wrong 3 times, "
        "then the platform shall lock the account."
    )
    p = parse(sentence, SUBJECTS)
    assert p.findings == []
    assert p.pattern == "complex"
