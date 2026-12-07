"""The same input gives the same bytes: no clock, no hash order, no file order."""

import json
import os
import re
import subprocess
import sys

from tests.conftest import run

DESCRIPTION = "Refunds over 500 EUR should be processed quickly if possible. See above."
TEXTS = [
    "If a refund exceeds 500 EUR, then the billing app shall require manager approval.",
    "When a refund is approved, the billing app shall pay it fast and log the sign-in.",
    "When a refund is approved, the billing app shall not pay it fast and log the sign in.",
]


def setup(repo):
    run("ticket", "create", "local", "--title", "Refunds", "--description", DESCRIPTION)
    for text in TEXTS:
        r = run("new", "-c", "billing-app", "-f", "refunds", "--source", "LOC-1", "--text", text)
        assert r.exit_code == 0, r.output


def test_assess_and_compare_print_the_same_bytes_twice(repo):
    setup(repo)
    commands = (["assess", "--json"], ["assess", "LOC-1", "--json"],
                ["compare", "LOC-1", "--json"], ["assess"], ["compare", "LOC-1"])  # fmt: skip
    for args in commands:
        first, second = run(*args), run(*args)
        assert first.stdout == second.stdout, args
        assert first.exit_code == second.exit_code


ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def values(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from values(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from values(v)
    else:
        yield obj


def test_no_timestamp_in_the_output(repo):
    setup(repo)
    for args in (["assess"], ["compare", "LOC-1"]):
        out = json.loads(run(*args, "--json").stdout)
        for v in values(out):
            assert not (isinstance(v, str) and ISO_TIME.search(v)), v
            assert not isinstance(v, float) or v * 10 == int(v * 10), v  # one decimal at most


def test_the_order_files_were_written_in_does_not_matter(repo):
    folder = repo / "requirements" / "platform"
    folder.mkdir(parents=True, exist_ok=True)
    a = "### PLAT-001\nThe platform shall be fast.\n\n- status: draft\n"
    b = "### PLAT-002\nThe platform shall log it.\n\n- status: draft\n"
    (folder / "b.md").write_text(b)
    (folder / "a.md").write_text(a)
    first = run("assess", "--json").stdout
    (folder / "a.md").unlink()
    (folder / "b.md").unlink()
    (folder / "a.md").write_text(a)
    (folder / "b.md").write_text(b)
    assert run("assess", "--json").stdout == first


SCRIPT = """
import json, sys
from earsie.core.quality import assess
from earsie.core.compare import compare, information_loss
texts = json.loads(sys.argv[1])
members = [(f"R{n}", assess(t, related=[(f"R{m}", u) for m, u in enumerate(texts[1:]) if m != n]))
           for n, t in enumerate(texts[1:])]
print(json.dumps([assess(t).to_dict() for t in texts]))
print(json.dumps(compare(assess(texts[0]), members, {"ambiguity": 1, "consistency": 1}, 70)))
"""


def test_the_same_under_any_hash_seed():
    outputs = set()
    for seed in ("0", "1", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        r = subprocess.run(
            [sys.executable, "-c", SCRIPT, json.dumps([DESCRIPTION, *TEXTS])],
            capture_output=True, text=True, env=env, check=True,
        )  # fmt: skip
        outputs.add(r.stdout)
    assert len(outputs) == 1
