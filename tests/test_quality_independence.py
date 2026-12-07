"""EARS compliance stays out of the quality score.

Structurally: the quality engine never imports the EARS parser and is given no
subjects, pattern or EARS findings. Behaviourally: pairs that differ only in
notation (modal verb, leading or trailing condition) score the same."""

import ast
import inspect
from pathlib import Path

import pytest

import earsie
from earsie.core.quality import assess

CORE = Path(earsie.__file__).parent / "core"
ENGINE = ["quality.py", "compare.py"]


@pytest.mark.parametrize("name", ENGINE)
def test_the_engine_does_not_import_the_ears_parser(name):
    tree = ast.parse((CORE / name).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imported.add(module)
            imported |= {f"{module}.{a.name}" for a in node.names}
    assert not any(m.split(".")[-1] == "ears" or m.endswith("ears.parse") for m in imported), (
        imported
    )


def test_assess_takes_no_ears_input():
    params = set(inspect.signature(assess).parameters)
    assert params.isdisjoint({"subjects", "pattern", "parsed", "findings"})


PAIRS = [
    ("The platform must respond quickly.", "The platform shall respond quickly."),
    (
        "The app should be user-friendly when a user signs in.",
        "When a user signs in, the app shall be user-friendly.",
    ),
    (
        "The platform will scan the upload within 5 seconds if an upload is larger than 2 MB.",
        "If an upload is larger than 2 MB, then the platform shall scan the upload "
        "within 5 seconds.",
    ),
    (
        "The billing app has to show a simple receipt while the order is open.",
        "While the order is open, the billing app shall show a simple receipt.",
    ),
    ("The platform needs to log every refund.", "The platform shall log every refund."),
    # from the second review
    (
        "The app shall queue the note if the user saves a note while the device is offline.",
        "While the device is offline, if the user saves a note, then the app shall queue the note.",
    ),
    (
        "The platform shall print a receipt where the printer module is installed.",
        "Where the printer module is installed, the platform shall print a receipt.",
    ),
    (
        "The platform shall print a receipt, where the printer module is installed.",
        "Where the printer module is installed, the platform shall print a receipt.",
    ),
    (
        "The platform is required to save the order within 2 seconds.",
        "The platform shall save the order within 2 seconds.",
    ),
    ("It stores the file.", "It shall store the file."),
    (
        "The platform shall delete the session when the user signs out.",
        "When the user signs out the platform shall delete the session.",
    ),
    (
        "The platform shall ship the order as soon as the payment clears.",
        "As soon as the payment clears, the platform shall ship the order.",
    ),
]


def signature(text):
    a = assess(text)
    return a.to_dict()["score"], a.status, sorted((i.rule, i.evidence.lower()) for i in a.issues)


@pytest.mark.parametrize(("plain", "ears"), PAIRS)
def test_notation_alone_does_not_change_the_score(plain, ears):
    assert signature(plain) == signature(ears)


def test_ears_syntax_does_not_rescue_a_poor_requirement():
    a = assess("The platform shall be fast and easy, etc., if possible.")
    assert a.status == "fail"
    assert a.dimension("ambiguity").status == "fail"
