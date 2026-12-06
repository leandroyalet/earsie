"""Hand-written matcher for EARS sentences.

Accepted shape, with every clause optional and clauses separated by commas:

    Where <feature>, while <state>, when <trigger>, if <condition>, then
    the <subject> shall <response>.

"During" is accepted in place of "While". As the EARS ruleset says, there is
exactly one system name: "the platform or the API shall" is an error.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .model import ERROR, Finding

ORDER = ("where", "while", "when", "if")
PATTERNS = {
    "where": "optional-feature",
    "while": "state-driven",
    "when": "event-driven",
    "if": "unwanted-behaviour",
}
UBIQUITOUS = "ubiquitous"
COMPLEX = "complex"

_SHALL = re.compile(r"(?<![\w-])shall(?![\w-])", re.I)
_OTHER_MODAL = re.compile(r"\b(must|should|will|may|can)\b", re.I)
_CLAUSE_START = re.compile(r"(?:^|,\s*)(where|while|during|when|if)\b", re.I)
# The paper allows "During" in place of "While" where it reads better.
ALIASES = {"during": "while"}
_THEN = re.compile(r",?\s*\bthen$", re.I)
_JOINED_SUBJECT = re.compile(r"\b(and|or)\s*$", re.I)


@dataclass
class Parsed:
    text: str
    pattern: str | None = None
    subject: str | None = None
    clauses: list[tuple[str, str]] = field(default_factory=list)
    response: str | None = None
    findings: list[Finding] = field(default_factory=list)

    def _error(self, rule: str, message: str) -> None:
        self.findings.append(Finding(rule, ERROR, message))


def _split_subject(head: str, subjects: Sequence[str]) -> tuple[str, str] | None:
    low = head.lower()
    for subject in sorted(subjects, key=len, reverse=True):
        s = subject.lower()
        if low.endswith(s) and (len(low) == len(s) or not low[-len(s) - 1].isalnum()):
            return head[: len(head) - len(s)], head[len(head) - len(s) :]
    return None


def _closest_subject(head: str, subjects: Sequence[str]) -> tuple[str, str, str] | None:
    """Best near-miss: (preamble, text found, declared subject)."""
    words = head.split()
    best: tuple[float, str, str, str] | None = None
    for subject in subjects:
        n = len(subject.split())
        found = " ".join(words[-n:])
        ratio = SequenceMatcher(None, found.lower(), subject.lower()).ratio()
        if ratio >= 0.75 and (best is None or ratio > best[0]):
            best = (ratio, " ".join(words[:-n]), found, subject)
    return best[1:] if best else None


def parse(text: str, subjects: Sequence[str]) -> Parsed:
    sentence = " ".join(text.split())
    p = Parsed(text=sentence)

    shall = _SHALL.search(sentence)
    if not shall:
        other = _OTHER_MODAL.search(sentence)
        hint = f" Replace '{other.group(1)}' with 'shall'." if other else ""
        p._error("ears-no-shall", f"A requirement must use 'shall'.{hint}")
        return p

    head = sentence[: shall.start()].rstrip()
    p.response = sentence[shall.end() :].strip().rstrip(".").strip()
    if not p.response:
        p._error("ears-empty-response", "Nothing follows 'shall'; state the system response.")

    split = _split_subject(head, subjects)
    if split:
        preamble, p.subject = split
    else:
        near = _closest_subject(head, subjects)
        declared = ", ".join(f"'{s}'" for s in subjects) or "none declared in earsie.toml"
        if not near:
            p._error(
                "ears-subject",
                f"The text before 'shall' must end with a declared subject ({declared}).",
            )
            return p
        preamble, found, suggestion = near
        p.subject = found
        p._error("ears-subject", f"Unknown subject '{found}'. Did you mean '{suggestion}'?")

    if m := _JOINED_SUBJECT.search(preamble):
        p._error(
            "ears-subject",
            f"'{m.group(1)}' before '{p.subject}' names more than one system; EARS has exactly "
            "one system name per requirement, so write one requirement per system.",
        )
        return p
    _parse_clauses(p, preamble.strip())
    return p


def _parse_clauses(p: Parsed, preamble: str) -> None:
    if not preamble:
        p.pattern = UBIQUITOUS
        return

    starts = list(_CLAUSE_START.finditer(preamble))
    if not starts or starts[0].start() != 0:
        stray = preamble[: starts[0].start()] if starts else preamble
        p._error(
            "ears-clause",
            f"Text before the subject must be a Where, While, When or If clause; "
            f"found '{stray.strip()}'.",
        )
        return

    for i, m in enumerate(starts):
        keyword = ALIASES.get(m.group(1).lower(), m.group(1).lower())
        end = starts[i + 1].start() if i + 1 < len(starts) else len(preamble)
        body = preamble[m.end() : end].strip().rstrip(",").strip()
        has_then = bool(_THEN.search(body))
        body = _THEN.sub("", body).rstrip(",").strip()
        last = i == len(starts) - 1
        if keyword == "if" and not (has_then and last):
            p._error("ears-if-then", "An If clause must be followed by 'then' and the subject.")
        elif keyword != "if" and has_then:
            p._error("ears-if-then", f"'then' is only used after an If clause, not {keyword!r}.")
        if not body:
            p._error("ears-clause", f"The {keyword.capitalize()} clause is empty.")
        p.clauses.append((keyword, body))

    ranks = [ORDER.index(k) for k, _ in p.clauses]
    keywords = [k for k, _ in p.clauses]
    for k in dict.fromkeys(keywords):
        if keywords.count(k) > 1:
            p._error(
                "ears-clause-order",
                f"'{k.capitalize()}' appears more than once; join its conditions with 'and'.",
            )
    if ranks != sorted(ranks):
        p._error(
            "ears-clause-order",
            "Clauses are out of order. Expected: Where, While, When, If ... then, "
            "followed by the subject.",
        )

    p.pattern = PATTERNS[keywords[0]] if len(p.clauses) == 1 else COMPLEX


def build(subject: str, response: str, clauses: Sequence[tuple[str, str]] = ()) -> str:
    """Assemble an EARS sentence from its slots, in canonical clause order."""
    parts = []
    for keyword, body in sorted(clauses, key=lambda c: ORDER.index(c[0])):
        parts.append(f"{keyword} {body},")
        if keyword == "if":
            parts.append("then")
    parts.append(f"{subject} shall {response}.")
    sentence = " ".join(parts)
    return sentence[0].upper() + sentence[1:]
