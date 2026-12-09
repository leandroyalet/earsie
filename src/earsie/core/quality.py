"""Requirement quality, measured whatever the notation.

Six dimensions (ambiguity, verifiability, completeness, atomicity,
understandability, consistency), each scored 0-100 from explicit word-pattern
rules, and a weighted overall score. The score is a heuristic: its rules,
penalties and weights are initial hypotheses that need empirical calibration,
not a proven measure of semantic quality.

EARS compliance is deliberately not part of it. This module never sees the EARS
parser, the declared subjects or EARS findings: a requirement scores the same
whether its condition leads ("When X, the platform shall Y") or trails ("The
platform must Y when X"), and whatever its modal verb. See services/quality.py
for where the two are reported side by side.

Pure: no I/O. Nothing here rewrites a requirement; it only reports.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field

from . import rules as words

RULESET_VERSION = "3"

DIMENSIONS = (
    "ambiguity",
    "verifiability",
    "completeness",
    "atomicity",
    "understandability",
    "consistency",
)
DEFAULT_WEIGHTS = {
    "ambiguity": 25,
    "verifiability": 20,
    "completeness": 20,
    "atomicity": 15,
    "understandability": 10,
    "consistency": 10,
}
DEFAULT_PASS_SCORE = 70

ISSUE, POTENTIAL = "issue", "potential"  # a detected defect, or a heuristic warning
CRITICAL, HIGH, MEDIUM, LOW = "critical", "high", "medium", "low"
SEVERITIES = (CRITICAL, HIGH, MEDIUM, LOW)
PASS, FAIL, NOT_ASSESSED = "pass", "fail", "not_assessed"

# What one occurrence of a rule costs its dimension, out of 100.
PENALTIES = {
    (ISSUE, CRITICAL): 60,
    (ISSUE, HIGH): 30,
    (ISSUE, MEDIUM): 16,
    (ISSUE, LOW): 6,
    (POTENTIAL, HIGH): 14,
    (POTENTIAL, MEDIUM): 8,
    (POTENTIAL, LOW): 4,
}


@dataclass(frozen=True)
class Rule:
    dimension: str
    kind: str
    severity: str
    message: str  # why it is a problem; {evidence} and other fields are filled in
    review: str  # what a person should look at; never a rewrite


def _rule(dimension: str, kind: str, severity: str, message: str, review: str) -> Rule:
    return Rule(dimension, kind, severity, message, review)


# Every rule, in exactly one dimension. Order matters: it breaks ties between
# overlapping issues and orders the output.
RULES: dict[str, Rule] = {
    # ambiguity
    "vague-term": _rule(
        "ambiguity", ISSUE, MEDIUM,
        "'{evidence}' is vague: readers can take it to mean different things.",
        "What observable, testable property '{evidence}' stands for.",
    ),
    "escape-clause": _rule(
        "ambiguity", ISSUE, HIGH,
        "'{evidence}' makes the requirement optional, so it can never fail.",
        "Whether the behaviour is required, and under which stated condition.",
    ),
    "and-or": _rule(
        "ambiguity", ISSUE, MEDIUM,
        "'and/or' leaves open whether one or both are required.",
        "Whether one, the other, or both are required.",
    ),
    "pronoun": _rule(
        "ambiguity", POTENTIAL, LOW,
        "Pronoun '{evidence}' after the modal verb may refer to more than one thing.",
        "What '{evidence}' refers to.",
    ),
    "mixed-and-or": _rule(
        "ambiguity", POTENTIAL, LOW,
        "'and' and 'or' in one clause ('{evidence}') can be grouped two ways.",
        "How the 'and' and 'or' parts group.",
    ),
    # verifiability
    "unmeasurable": _rule(
        "verifiability", ISSUE, HIGH,
        "'{evidence}' has no number or unit to test against.",
        "The quantity and unit that would make '{evidence}' testable.",
    ),
    "unverifiable-outcome": _rule(
        "verifiability", ISSUE, MEDIUM,
        "'{evidence}' names a direction, not a result that can pass or fail.",
        "The result that counts as done.",
    ),
    "missing-threshold": _rule(
        "verifiability", POTENTIAL, MEDIUM,
        "'{evidence}' usually needs a threshold, and none is given.",
        "Whether a threshold is needed here, or is stated in another requirement.",
    ),
    "absolute": _rule(
        "verifiability", POTENTIAL, LOW,
        "'{evidence}' allows no exception; a test can only sample it.",
        "Whether there are exceptions, and how the claim will be verified.",
    ),
    # completeness
    "missing-response": _rule(
        "completeness", ISSUE, CRITICAL,
        "{why}: the expected behaviour is missing.",
        "The behaviour that is required.",
    ),
    "unrecognised-behaviour": _rule(
        "completeness", POTENTIAL, MEDIUM,
        "No obligation or verb is recognised in '{evidence}', though it reads like a "
        "clause; the behaviour may not be stated.",
        "Check that the behaviour is stated: who or what does what.",
    ),
    "placeholder": _rule(
        "completeness", ISSUE, CRITICAL,
        "'{evidence}' marks content that is still missing.",
        "The missing value or decision.",
    ),
    "missing-actor": _rule(
        "completeness", ISSUE, HIGH,
        "No actor before '{evidence}': it does not say who or what acts.",
        "Which system or person is responsible.",
    ),
    "passive-voice": _rule(
        "completeness", POTENTIAL, MEDIUM,
        "Passive '{evidence}' with no 'by' does not say who or what acts.",
        "Who or what performs the action.",
    ),
    "undefined-reference": _rule(
        "completeness", POTENTIAL, MEDIUM,
        "'{evidence}' points to text outside the requirement.",
        "The content referred to, named explicitly.",
    ),
    # atomicity
    "multiple-sentences": _rule(
        "atomicity", ISSUE, HIGH,
        "More than one sentence ('{evidence}' follows the first); it may hold several "
        "requirements.",
        "Whether each sentence is a requirement of its own.",
    ),
    "multiple-obligations": _rule(
        "atomicity", ISSUE, HIGH,
        "More than one obligation ('{evidence}' is a second one).",
        "Whether each obligation is a requirement of its own.",
    ),
    "joined-response": _rule(
        "atomicity", POTENTIAL, MEDIUM,
        "The behaviour may join several actions ('{evidence}').",
        "Whether each action is tested, and passes or fails, on its own.",
    ),
    # understandability
    "long-sentence": _rule(
        "understandability", ISSUE, MEDIUM,
        "{n} words in one sentence; past {limit} a sentence is hard to read and review.",
        "Whether the sentence can be shorter, or holds more than one requirement.",
    ),
    "too-many-conditions": _rule(
        "understandability", ISSUE, MEDIUM,
        "{n} conditions in one requirement; past {limit} the combinations are hard to follow.",
        "Whether a decision table, or several requirements, state the combinations better.",
    ),
    "nested-conditions": _rule(
        "understandability", POTENTIAL, MEDIUM,
        "'{evidence}' starts a condition inside another condition.",
        "Which condition depends on which.",
    ),
    "wordy-phrase": _rule(
        "understandability", POTENTIAL, LOW,
        "'{evidence}' is a long way of saying something short.",
        "Whether a shorter phrase says the same.",
    ),
    # consistency: over a requirement and those related to it
    "conflicting-response": _rule(
        "consistency", ISSUE, CRITICAL,
        "Contradicts {other}: same actor and conditions, and one of the two says 'not'.",
        "Which of the two requirements holds.",
    ),
    "conflicting-value": _rule(
        "consistency", POTENTIAL, HIGH,
        "Differs from {other} only in its numbers ('{evidence}' here).",
        "Which value holds, or whether the conditions really differ.",
    ),
    "inconsistent-term": _rule(
        "consistency", POTENTIAL, LOW,
        "'{evidence}' is also written {variants} in related requirements.",
        "Which spelling of the term to use throughout.",
    ),
}  # fmt: skip

# ---------------------------------------------------------------- segmentation

# Obligation markers, whatever the notation: modal verbs, and the phrases that
# say the same ("is required to", "needs to", "has to", a user story's "I want to").
OBLIGATION_MARKERS = (
    "shall", "must", "should", "will", "would", "may", "can",
    "is required to", "are required to", "need to", "needs to", "has to", "have to",
    "want to", "wants to",
)  # fmt: skip
_MODAL = re.compile(
    r"(?<![\w-])(?:"
    + "|".join(m.replace(" ", r"\s+") for m in sorted(OBLIGATION_MARKERS, key=len, reverse=True))
    + r")(?![\w-])",
    re.I,
)
_KEYWORD = r"when|whenever|while|during|if|unless|once|as\s+soon\s+as|provided\s+that"
# "as soon as possible" is a vague time, not a condition.
_ASAP = re.compile(r"as\s+soon\s+as\s+(?:possible|practicable|practical|feasible)\b", re.I)
_LEADING = re.compile(rf"(?!{_ASAP.pattern})(?:{_KEYWORD}|where)(?![\w-])", re.I)
_TRAILING = re.compile(rf"(?<![\w-])(?!{_ASAP.pattern})(?:{_KEYWORD}|where)(?![\w-])", re.I)
_NEXT_CLAUSE = re.compile(rf",\s*(?:{_KEYWORD}|where)(?![\w-])", re.I)
# Keywords that start a further condition in a chain ("if X while Y"), with or
# without a comma; inside a relative clause ("a file that was saved while ...")
# they start a nested one instead.
_CHAIN = re.compile(
    rf"(?<![\w-])(?!{_ASAP.pattern})(?:when|whenever|while|if|unless|as\s+soon\s+as"
    r"|provided\s+that)(?![\w-])",
    re.I,
)
_RELATIVE = re.compile(r"(?<![\w-])(?:who|which|that|whose)(?![\w-])", re.I)
# Where a subject starts, when no comma sets it off from a leading condition.
_SUBJECT_START = re.compile(
    r"(?<![\w-])(?:the|a|an|each|every|all|any|this|these|those|its|their|our|my|your"
    r"|it|they|we|i|he|she|you)(?![\w-])",
    re.I,
)


def _third_person(verb: str) -> str:
    if verb.endswith("y") and verb[-2] not in "aeiou":
        return verb[:-1] + "ies"
    return verb + ("es" if verb.endswith(("s", "sh", "ch", "x", "z")) else "s")


# A stated action with no obligation marker ("The platform stores the order",
# "The data is encrypted"): a copula or auxiliary, or a known verb in its
# third-person form, or in its base form after a plural subject ("Users export").
FINITE_VERBS = ("is", "are", "was", "were", "has", "have", "does", "do")
_FINITE = re.compile(
    rf"(?<![\w-])(?:{'|'.join(FINITE_VERBS + tuple(_third_person(v) for v in words._VERBS))})"
    r"(?![\w-])",
    re.I,
)
_BASE_VERB = re.compile(rf"(?<![\w-])(?:{'|'.join(words._VERBS)})(?![\w-])", re.I)
_NOT_PLURAL = frozenset(
    "this his its is was has does thus plus us yes status process as across unless less "
    "besides towards afterwards always sometimes perhaps news whereas".split()
)
_NOT_SUBJECT = frozenset(
    "a an the each every all any its their this that these those one no our my your "
    "of in on at by for with from to into onto over under within per via and or".split()
)
# Any word followed by an object, after a subject: "The platform refunds the
# payment", "The users approve each refund".
_BEFORE_OBJECT = re.compile(rf"(?<![\w-])[^\W\d_]+(?={words._OBJECT_START.pattern})", re.I)


def _plural(word: str) -> bool:
    return (
        len(word) > 3
        and word.endswith("s")
        and not word.endswith("ss")
        and (word not in _NOT_PLURAL)
    )


_WORD = re.compile(r"[^\W\d_][\w'-]*")


def _after_plural(text: str, a: int, b: int) -> re.Match[str] | None:
    """A word after a plural subject with more words after it: "Managers approve
    refunds", "The users approve refunds". Not a preposition, an -ing or -ly word."""
    found = list(_WORD.finditer(text, a, b))
    for prev, m, _ in zip(found, found[1:], found[2:], strict=False):
        p, w = prev.group(0).lower(), m.group(0).lower()
        if _plural(p) and p not in _NOT_SUBJECT and w not in _NOT_SUBJECT and (
            not w.endswith(("ing", "ly"))
        ):  # fmt: skip
            return m
    return None


def _clause_like(text: str, spans) -> bool:
    """Whether a text with no recognised action still reads like a clause: three
    words or more, with a word after a noun-like one (not a determiner or a
    preposition) and more words after it. "The export button" and "The settings
    of the user" do not; "Managers sign off refunds" or another language may."""
    for a, b in spans:
        found = [m.group(0).lower() for m in _WORD.finditer(text, a, b)]
        if any(
            prev not in _NOT_SUBJECT and w not in _NOT_SUBJECT and not w.endswith("ing")
            for prev, w in zip(found, found[1:-1], strict=False)
        ):
            return True
    return False


def _finite(text: str, a: int, b: int) -> re.Match[str] | None:
    """The first stated action in text[a:b] (see FINITE_VERBS): a copula or
    auxiliary, a known verb's third-person form, a known verb after a plural
    subject, any word after a subject and before an object whose form says it
    is a verb ("refunds the", "they approve the"), or a word after a plural
    subject followed by more words ("Managers approve refunds")."""
    found = [m for m in (_FINITE.search(text, a, b), _after_plural(text, a, b)) if m]
    for m in (*_BASE_VERB.finditer(text, a, b), *_BEFORE_OBJECT.finditer(text, a, b)):
        before = text[a : m.start()].split()
        prev = before[-1].lower() if before else ""
        word = m.group(0).lower()
        if m.re is _BEFORE_OBJECT and (not prev or prev in _NOT_SUBJECT or word in _NOT_SUBJECT):
            continue
        if prev in ("i", "we", "you", "they") or _plural(prev) or (
            m.re is _BEFORE_OBJECT and _plural(word)
        ):  # fmt: skip
            found.append(m)
    return min(found, key=lambda m: m.start()) if found else None


_THEN = re.compile(r"(?<![\w-])then(?![\w-])", re.I)
_AND_OR_START = re.compile(r"(?:and|or)(?![\w-])", re.I)
_END_PUNCTUATION = ".!?;:"


@dataclass(frozen=True)
class Clause:
    keyword: str
    body: str
    start: int  # of the body, in Statement.text
    end: int


@dataclass(frozen=True)
class Statement:
    """A requirement cut into notation-neutral parts.

    `conditions` are the bodies of condition clauses, leading or trailing; `main`
    is the text without them; `predicate` is the part of `main` after the first
    modal verb (all of `main` when there is none). Spans index into `text`.
    """

    text: str
    sentence_spans: tuple[tuple[int, int], ...] = ()
    clauses: tuple[Clause, ...] = ()
    main_spans: tuple[tuple[int, int], ...] = ()
    predicate_spans: tuple[tuple[int, int], ...] = ()
    modal: tuple[int, int] | None = None  # the first obligation marker in the main clause
    # The first obligation marker, stated action or imperative verb: where the
    # required behaviour starts. None when no behaviour is recognised at all.
    head: tuple[int, int] | None = None
    actorless: tuple[int, int] | None = None  # where an actor is missing, if it is

    @property
    def sentences(self) -> tuple[str, ...]:
        return tuple(self.text[a:b] for a, b in self.sentence_spans)

    @property
    def conditions(self) -> tuple[str, ...]:
        return tuple(c.body for c in self.clauses)

    @property
    def main(self) -> str:
        return " ".join(self.text[a:b] for a, b in self.main_spans)

    @property
    def predicate(self) -> str:
        return " ".join(self.text[a:b] for a, b in self.predicate_spans)

    @property
    def actor_missing(self) -> bool:
        return self.actorless is not None


def _trim(text: str, a: int, b: int, chars: str = "", lead: str = "") -> tuple[int, int]:
    """(a, b) without surrounding whitespace, `lead` at the start and `chars` at the end."""
    while a < b and (text[a].isspace() or text[a] in lead):
        a += 1
    while b > a and (text[b - 1].isspace() or text[b - 1] in chars):
        b -= 1
    return a, b


def _parts(text: str, a: int, b: int) -> list[tuple[int, int]]:
    """The comma-separated parts of text[a:b], trimmed."""
    out, start = [], a
    for i in range(a, b):
        if text[i] == ",":
            out.append(_trim(text, start, i))
            start = i + 1
    out.append(_trim(text, start, b))
    return out


# Two-word verbs that start an instruction ("Log in with SSO"): their first word
# alone is often a noun ("the log"), so they are known as a pair.
PHRASAL_VERBS = (
    "back up", "carry out", "check in", "check out", "clean up", "fill in", "fill out",
    "hand over", "log in", "log off", "log on", "log out", "look up", "opt in", "opt out",
    "pick up", "power off", "power on", "roll back", "set up", "shut down", "sign in",
    "sign out", "sign up", "start up", "switch off", "switch on", "top up", "turn off",
    "turn on", "write down",
)  # fmt: skip
_SPACE = r"\s+"
_PHRASAL = re.compile(
    rf"(?:{'|'.join(v.replace(' ', _SPACE) for v in PHRASAL_VERBS)})(?![\w-])", re.I
)
# Words that start a sentence and an object-like phrase without being a verb:
# "Then the node reboots", "Also the cache".
_NOT_IMPERATIVE = frozenset(
    "also only then now here there so thus otherwise finally first next after before "
    "both either neither not just even still again maybe perhaps please always never "
    "however hence therefore because since like as about during without through "
    "throughout until between among upon against around behind beyond despite except "
    "inside outside toward towards beside along across".split()
)
_DETERMINER = re.compile(
    r"\s+(?:the|a|an|each|every|all|any|this|these|those|its|their|our|my|your)(?![\w-])",
    re.I,
)


# Verbs the suffix checks below would refuse ("Supply", "Embed", "Bring", "Focus").
IMPERATIVE_VERBS = frozenset(
    "apply comply multiply reply supply embed feed seed speed shed bring ping ring "
    "string focus".split()
)


def _imperative(text: str, a: int, b: int) -> bool:
    """A sentence that starts with a bare verb, as 'Send a receipt': a known verb
    and its object, a two-word verb ('Log in'), or any word that is not a plural,
    an -ing, -ed or -ly form, or a linking word, followed by a determiner
    ('Archive the order', 'Purge each token')."""
    if _PHRASAL.match(text, a, b):
        return True
    m = re.match(r"([A-Za-z]+)\b", text[a:b])
    if not m:
        return False
    word, rest = m.group(1).lower(), text[a + m.end() : b]
    if word in words._VERBS:
        if word in words._NOUN_OR_VERB:
            return bool(words._OBJECT_START.match(rest))
        return bool(re.match(r"\s+\w", rest))
    if word in IMPERATIVE_VERBS:
        return bool(_DETERMINER.match(rest))
    return bool(
        _DETERMINER.match(rest)
        and not _plural(word)
        and word not in _NOT_SUBJECT
        and word not in _NOT_IMPERATIVE
        and not word.endswith(("ing", "ed", "ly"))
    )


def _leading(text: str, a: int, head_end: int, has_modal: bool):
    """Leading condition clauses of a sentence starting at `a`, up to `head_end`
    (the modal verb, or the end of the sentence when there is none).
    Returns (clauses, where the main clause starts, whether its actor is unknown)."""
    clauses: list[list] = []  # [keyword, body start, body end]
    parts = _parts(text, a, head_end)
    for i, (ps, pe) in enumerate(parts):
        last = i == len(parts) - 1
        m = _LEADING.match(text, ps, pe)
        if m and not words._ESCAPE.match(text, ps, pe):  # "If possible," is no condition
            body_start = m.end()
            then = _THEN.search(text, body_start, pe)
            if then:
                clauses.append([m.group(0), body_start, then.start()])
                return clauses, then.end(), False
            clauses.append([m.group(0), body_start, pe])
            continue
        if clauses and (then := _THEN.match(text, ps, pe)):
            return clauses, then.end(), False
        if not clauses:
            return clauses, a, False
        if ps == pe:  # nothing between the last comma and the modal verb
            return clauses, pe, False
        if has_modal and not last:
            clauses[-1][2] = pe  # a comma inside the condition
            continue
        if not has_modal and _AND_OR_START.match(text, ps, pe):
            clauses[-1][2] = pe
            continue
        return clauses, ps, False
    # Every part was a condition: no comma sets the subject off ("When X the
    # platform shall Y"). The subject is taken to start at the last determiner or
    # pronoun before the verb; with none, whether there is an actor is unknown.
    last = clauses[-1]
    verb_at: int | None = head_end
    if not has_modal:
        verb_at, pos = None, last[1]
        while m := _finite(text, pos, head_end):
            verb_at, pos = m.start(), m.end()
    if verb_at is not None:
        body_start = _trim(text, last[1], verb_at)[0]
        subjects = [m for m in _SUBJECT_START.finditer(text, body_start + 1, verb_at)]
        if subjects:
            last[2] = subjects[-1].start()
            return clauses, subjects[-1].start(), False
    return clauses, head_end, has_modal


def _chain(text: str, keyword: str, bs: int, be: int) -> list[tuple[str, int, int]]:
    """A condition body cut where a further condition starts ("the user saves a
    note while the device is offline"), so that a chain of conditions reads the
    same with or without commas, leading or trailing. A keyword inside a relative
    clause stays: that condition is nested (see the nested-conditions rule)."""
    out, start = [], bs
    for m in _CHAIN.finditer(text, bs, be):
        if (
            m.start() < start
            or _RELATIVE.search(text, start, m.start())
            or words._ESCAPE.match(text, m.start(), be)
        ):
            continue
        x, y = _trim(text, start, m.start(), ",")
        if j := re.search(r"[\s,]+(?:and|or)$", text[x:y], re.I):
            y = x + j.start()
        if x < y:
            out.append((keyword, x, y))
            keyword, start = m.group(0), m.end()
    out.append((keyword, *_trim(text, start, be, ",")))
    return out


def _main_modal(text: str, a: int, b: int) -> re.Match[str] | None:
    """In a sentence that starts with a condition, the modal verb of the main
    clause: the first one whose comma-separated part is a subject (or nothing),
    not a condition ("When the user must sign in, the app shall ...")."""
    for m in _MODAL.finditer(text, a, b):
        comma = text.rfind(",", a, m.start())
        ps = _trim(text, comma + 1, m.start())[0] if comma != -1 else a
        if comma != -1 and not _LEADING.match(text, ps, m.start()):
            return m
        if _THEN.search(text, ps, m.start()):
            return m
    return None


def _trailing(text: str, start: int, end: int) -> list[tuple[str, int, int, int, int]]:
    """Condition clauses after the main clause: (keyword, clause start, body start,
    body end, clause end). A clause set off by a comma ends at the next comma."""
    out = []
    pos = start
    while m := _TRAILING.search(text, pos, end):
        kw_start = m.start() + len(m.group(0)) - len(m.group(0).lstrip())
        keyword = text[kw_start : m.end()]
        if words._ESCAPE.match(text, kw_start, end):
            pos = m.end()  # "if possible" is an escape clause, not a condition
            continue
        before = text[start:kw_start].rstrip()
        comma = before.endswith(",")
        clause_start = start + len(before) - (1 if comma else 0)
        if comma and (nxt := text.find(",", m.end(), end)) != -1:
            body_end = clause_end = nxt
        else:
            n = _NEXT_CLAUSE.search(text, m.end(), end)
            body_end = clause_end = n.start() if n else end
        bs, be = _trim(text, m.end(), body_end, ",")
        if bs == be:  # "once" as an adverb, not a condition
            pos = m.end()
            continue
        out.append((keyword, clause_start, bs, be, clause_end))
        pos = clause_end
    return out


_DOTTED = re.compile(r"(?:\b[^\W\d_]\.)+$")  # "U.S.", "a.m."


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    """Sentences as `check` splits them, except that an abbreviation with dots
    followed by a lower-case word does not end one ("U.S. users", "a.m. daily").
    Any other period does, so that the items of a list stay sentences."""
    out: list[tuple[int, int]] = []
    quotations = _quotations(text)
    for a, b, _ in words.sentence_spans(text):
        if out and (
            (_DOTTED.search(text, out[-1][0], out[-1][1]) and text[a].islower())
            or any(q < out[-1][1] < r for q, r in quotations)  # 'Failed. Try again.'
        ):
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def segment(text: str) -> Statement:
    """Cut a requirement into sentences, conditions, main clause and predicate."""
    text = " ".join(text.split())
    sentences = _sentence_spans(text)
    clauses: list[Clause] = []
    mains: list[tuple[int, int]] = []
    predicate: list[tuple[int, int]] = []
    stated: list[tuple[int, int]] = []  # predicates from a stated action, when no modal
    first_modal: tuple[int, int] | None = None
    head: tuple[int, int] | None = None
    actorless: tuple[int, int] | None = None

    def add(keyword: str, bs: int, be: int) -> None:
        for kw, x, y in _chain(text, " ".join(keyword.lower().split()), bs, be):
            clauses.append(Clause(kw.lower(), text[x:y], x, y))

    for a, b in sentences:
        a, b = _trim(text, a, b, _END_PUNCTUATION)
        modal = _MODAL.search(text, a, b)
        unknown_actor = False
        main_start = a
        if _LEADING.match(text, a, b):
            modal = _main_modal(text, a, b) or modal
            found, main_start, unknown_actor = _leading(
                text, a, modal.start() if modal else b, modal is not None
            )
            for keyword, bs, be in found:
                add(keyword, *_trim(text, bs, be, ","))
            main_start = _trim(text, main_start, b)[0]
            modal = _MODAL.search(text, main_start, b)
        search_from = modal.end() if modal else main_start + 1
        cut = main_start
        segments = []
        for keyword, cs, bs, be, ce in _trailing(text, search_from, b):
            segments.append(_trim(text, cut, cs, ",", ","))
            add(keyword, bs, be)
            cut = ce
        segments.append(_trim(text, cut, b, ",", ","))
        segments = [(x, y) for x, y in segments if x < y]
        mains += segments
        if modal and first_modal is None:
            first_modal = (modal.start(), modal.end())
        if first_modal:
            predicate += [
                _trim(text, max(x, first_modal[1]), y)
                for x, y in segments
                if y > first_modal[1] and _trim(text, max(x, first_modal[1]), y)[0] < y
            ]
        verb = None
        if not modal:
            verb = next((m for x, y in segments if (m := _finite(text, x, y))), None)
            if verb:
                stated += [(max(x, verb.start()), y) for x, y in segments if y > verb.start()]
            else:
                stated += segments
        imperative = not modal and not verb and _imperative(text, main_start, b)
        if head is None:
            if modal:
                head = (modal.start(), modal.end())
            elif verb:
                head = (verb.start(), verb.end())
            elif imperative:
                head = (main_start, main_start + len(text[main_start:b].split()[0]))
        if actorless is None and not unknown_actor:
            if modal and not text[main_start : modal.start()].strip(" ,"):
                actorless = (modal.start(), modal.end())
            elif imperative:
                actorless = (main_start, main_start + len(text[main_start:b].split()[0]))
    if first_modal is None:
        predicate = stated
    return Statement(
        text=text,
        sentence_spans=tuple(sentences),
        clauses=tuple(clauses),
        main_spans=tuple(mains),
        predicate_spans=tuple(predicate),
        modal=first_modal,
        head=head,
        actorless=actorless,
    )


# ---------------------------------------------------------------- results


@dataclass
class Issue:
    rule: str
    dimension: str
    severity: str
    kind: str
    evidence: str
    message: str
    review: str
    start: int = 0  # span of the evidence in the normalised text
    end: int = 0
    penalty: int = 0
    suppressed_by: str | None = None
    other: str | None = None  # the related requirement a consistency issue is about

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "dimension": self.dimension,
            "severity": self.severity,
            "kind": self.kind,
            "evidence": self.evidence,
            "message": self.message,
            "review": self.review,
            "penalty": self.penalty,
            "suppressed_by": self.suppressed_by,
        }


@dataclass
class DimensionResult:
    name: str
    weight: int
    status: str
    score: int | None
    reason: str | None = None
    penalty: int = 0

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "weight": self.weight,
            "status": self.status,
            "score": self.score,
            "reason": self.reason,
            "penalty": self.penalty,
        }


def tenths(value: int | None) -> float | None:
    """A score kept as an integer number of tenths, as JSON shows it."""
    return None if value is None else value / 10


@dataclass
class Assessment:
    text: str
    status: str
    score: int | None  # tenths of a point: 956 is 95.6
    dimensions: list[DimensionResult] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    reason: str | None = None  # why it is not assessed, if it is not

    @property
    def critical(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == CRITICAL and not i.suppressed_by]

    def dimension(self, name: str) -> DimensionResult:
        return next(d for d in self.dimensions if d.name == name)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "score": tenths(self.score),
            "reason": self.reason,
            "dimensions": [d.to_dict() for d in self.dimensions],
            "issues": [i.to_dict() for i in self.issues],
            "critical": [i.to_dict() for i in self.critical],
        }


# ---------------------------------------------------------------- detection


def _phrases(*phrases: str) -> re.Pattern[str]:
    alt = "|".join(p.replace(" ", r"\s+") for p in sorted(phrases, key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{alt})(?![\w-])", re.I)


# Verbs that state a direction rather than a result. Past participles are left
# out: "an enhanced mode" names a thing, not an outcome.
UNVERIFIABLE = (
    "maximise", "maximize", "maximises", "maximizes", "maximising", "maximizing",
    "minimise", "minimize", "minimises", "minimizes", "minimising", "minimizing",
    "optimise", "optimize", "optimises", "optimizes", "optimising", "optimizing",
    "improve", "improves", "improving", "enhance", "enhances", "enhancing",
    "strive", "strives", "striving", "aim to", "aims to", "aiming to",
    "try to", "tries to", "trying to", "attempt to", "attempts to", "attempting to",
)  # fmt: skip
# Qualities that are usually specified with a number.
THRESHOLD_TERMS = (
    "response time", "response times", "latency", "throughput", "performance",
    "availability", "capacity", "timeout", "timeouts", "time-out", "uptime",
    "scalable", "scalability",
)  # fmt: skip
ABSOLUTES = ("always", "never", "at all times", "in all cases", "under all circumstances")
PLACEHOLDERS = (
    "TBD", "TBC", "to be defined", "to be determined", "to be confirmed", "to be decided",
)  # fmt: skip
UNDEFINED_REFERENCES = (
    "as described above", "as described below", "as described earlier", "as described elsewhere",
    "as defined above", "as defined below", "as defined earlier", "as defined elsewhere",
    "as specified above", "as specified below", "as specified earlier", "as specified elsewhere",
    "as mentioned above", "as mentioned below", "as mentioned earlier", "as mentioned elsewhere",
    "as stated above", "as stated below", "as stated earlier", "as stated elsewhere",
    "see above", "see below", "the aforementioned", "the former", "the latter",
    "same as above", "same as before",
)  # fmt: skip
WORDY_PHRASES = (
    "in the event that", "due to the fact that", "in order to", "for the purpose of",
    "with the exception of", "notwithstanding",
)  # fmt: skip
OBLIGATIONS = ("shall", "must", "should")
LONG_SENTENCE = 40  # words: past this, an issue
LONG_SENTENCE_WARNING = 30  # past this, a potential issue
MAX_CONDITIONS = words.MAX_CONDITIONS
NUMBER_WINDOW = (3, 6)  # words before and after an unmeasurable word where a number counts

_UNVERIFIABLE = _phrases(*UNVERIFIABLE)
_THRESHOLD = _phrases(*THRESHOLD_TERMS)
_ABSOLUTE = _phrases(*ABSOLUTES)
# TODO only in capitals: "a todo list" is a thing, not a gap.
_PLACEHOLDER = re.compile(
    rf"{_phrases(*PLACEHOLDERS).pattern}|(?<![\w-])(?-i:TODO)(?![\w-])|\?{{3,}}", re.I
)
_UNDEFINED_REFERENCE = _phrases(*UNDEFINED_REFERENCES)
# "the former owner" is an adjective; as a reference, "the former" ends a phrase.
_PRONOUN_USE = re.compile(
    r"\s*(?:[,.;:!?)]|$|(?:is|are|was|were|shall|must|should|will|can|may)\b)", re.I
)
_CONJUNCTION = re.compile(r"(?:as|so) long as\b", re.I)
_AS_SOON_AS = re.compile(r"as\s+soon\s+as\b", re.I)
_QUOTED = re.compile(r'(?<!\d)"[^"]*"|“[^”]*”|‘[^’]*’|(?<!\w)\'[^\']*\'(?!\w)')
# Rules about the requirement's own wording: a match wholly inside a quotation
# (a message, a label) is content, not wording. Not `placeholder`: a quoted "TBD"
# is a message still to be written.
WORDING_RULES = frozenset(
    "vague-term escape-clause and-or pronoun mixed-and-or unmeasurable unverifiable-outcome "
    "missing-threshold absolute passive-voice undefined-reference "
    "joined-response nested-conditions wordy-phrase".split()
)


# A definition right after a vague term: "fast, meaning within 2 seconds", "fast
# (under 2 s)". With a number in its first DEFINITION_WORDS words the term is defined.
_DEFINITION = re.compile(
    r"\s*(?:,\s*(?:meaning|which\s+means|i\.\s?e\.|that\s+is|defined\s+as|namely)(?!\w),?|\(|:"
    r"|\s[-–—])",
    re.I,
)
DEFINITION_WORDS = 6
# A measurement: a number after a comparator ("within 2", "under 2", "< 200"), or
# with a unit ("2 seconds", "800 ms", "95%"). Not a number in an identifier or a
# reference ("REQ-12", "WCAG 2.1", "section 4").
_MEASURE_NUMBER = r"(?<![\w.-])\d+(?:[.,]\d+)?"
_MEASUREMENT = re.compile(
    r"(?:(?<![\w-])(?:within|under|below|above|over|less\s+than|more\s+than|fewer\s+than"
    r"|at\s+most|at\s+least|up\s+to|no\s+more\s+than|in)\s+|[<>≤≥]=?\s*)"
    + _MEASURE_NUMBER
    + r"|"
    + _MEASURE_NUMBER
    + r"\s*(?:%|percent|ms|milliseconds?|s|secs?|seconds?|min|mins|minutes?|h|hours?"
    r"|days?|kb|mb|gb|tb|px|pt|fps|hz|khz|mhz|ghz|rpm|clicks?|taps?|steps?|users?"
    r"|requests?|items?|characters?)(?![\w-])",
    re.I,
)


def _defined(text: str, end: int) -> bool:
    """Whether the vague term ending at `end` is defined by a measurement right after it."""
    m = _DEFINITION.match(text, end)
    window = " ".join(text[m.end() :].split()[:DEFINITION_WORDS]) if m else ""
    return bool(m) and bool(_MEASUREMENT.search(window))


def _quotations(text: str) -> list[tuple[int, int]]:
    """Quoted spans of a normalised text; not a quotation that holds the whole text,
    which is a requirement written in quotes."""
    spans = [(m.start(), m.end()) for m in _QUOTED.finditer(text)]
    return [(q, r) for q, r in spans if q > 0 or text[r:].strip(_END_PUNCTUATION + " ")]


_ESCAPE_BEFORE = re.compile(rf"(?:{words._ESCAPE.pattern})\s*$", re.I)
_REPORTING = re.compile(r"(?<![\w-])that(?![\w-])", re.I)
_BOUNDARY = re.compile(r"[,;]|(?<![\w-])(?:and|or)(?![\w-])", re.I)


def _reported(text: str, a: int, b: int) -> bool:
    """Whether text[a:b], between two modal verbs, makes the second part of what the
    first reports: a 'that' with no comma, 'and' or 'or' after it."""
    found = list(_REPORTING.finditer(text, a, b))
    return bool(found) and not _BOUNDARY.search(text, found[-1].end(), b)


_WORDY = _phrases(*WORDY_PHRASES)
_OBLIGATION = _phrases(*OBLIGATIONS)
_DIGIT = re.compile(r"\d")
_AND = re.compile(r"(?<![\w/-])and(?![\w/-])", re.I)
_OR = re.compile(r"(?<![\w/-])or(?![\w/-])", re.I)


def _in(spans, find, text: str) -> list[tuple[int, int, str]]:
    """Run a detector over parts of `text`, with spans that index into `text`."""
    return [(a + s, a + e, f) for a, b in spans for s, e, f in find(text[a:b])]


class _Found:
    def __init__(self, st: Statement) -> None:
        self.st = st
        self.issues: list[Issue] = []
        self._seen: set[tuple[str, str]] = set()

    def add(self, rule: str, start: int, end: int, evidence: str | None = None, **fields):
        evidence = " ".join((self.st.text[start:end] if evidence is None else evidence).split())
        key = (rule, evidence.lower())
        if key in self._seen:
            return
        self._seen.add(key)
        r = RULES[rule]
        kind, severity = fields.pop("kind", r.kind), fields.pop("severity", r.severity)
        self.issues.append(
            Issue(
                rule, r.dimension, severity, kind, evidence,
                r.message.format(evidence=evidence, **fields),
                r.review.format(evidence=evidence, **fields),
                start, end, other=fields.get("other"),
            )
        )  # fmt: skip

    def each(self, rule: str, spans) -> None:
        for start, end, _ in spans:
            self.add(rule, start, end)


def _mixed_and_or(text: str) -> list[tuple[int, int, str]]:
    """'and' and 'or' in one clause, with no comma between them."""
    out = []
    start = 0
    for part in re.split(r"([,;.!?:])", text):
        ands, ors = list(_AND.finditer(part)), list(_OR.finditer(part))
        if ands and ors:
            a = min(ands[0].start(), ors[0].start())
            b = max(ands[0].end(), ors[0].end())
            out.append((start + a, start + b, part[a:b]))
        start += len(part)
    return out


def detect(
    st: Statement,
    vague_extra: tuple[str, ...] | list[str] = (),
    vague_ignore: tuple[str, ...] | list[str] = (),
) -> list[Issue]:
    """Every rule's raw issues for one statement, each distinct evidence once,
    before overlaps and subsumed rules are resolved."""
    text = st.text
    f = _Found(st)
    everywhere = ((0, len(text)),)
    quoted = _quotations(text)

    def sentence_of(start: int) -> str:
        return next((text[a:b] for a, b in st.sentence_spans if a <= start < b), text)

    def unquantified(spans):
        """Words with no number in the same sentence."""
        return [s for s in spans if not _DIGIT.search(sentence_of(s[0]))]

    def unmeasured(spans):
        """Words with no number close by (NUMBER_WINDOW)."""
        before, after = NUMBER_WINDOW
        return [
            (a, b, w)
            for a, b, w in spans
            if not _DIGIT.search(" ".join(text[b : b + 400].split()[:after]))
            and not _DIGIT.search(" ".join(text[max(0, a - 400) : a].split()[-before:]))
        ]

    f.each(
        "vague-term",
        [v for v in words.vague(text, vague_extra, vague_ignore) if not _defined(text, v[1])],
    )
    f.each("escape-clause", words.escapes(text))
    f.each("and-or", words.and_or(text))
    f.each("pronoun", _in(st.predicate_spans, words.pronouns, text))
    f.each("mixed-and-or", _mixed_and_or(text))

    f.each(
        "unmeasurable",
        [
            w
            for w in unmeasured(words.unmeasurable(text))
            if not _CONJUNCTION.match(text, max(0, w[0] - 3))
            and not (_AS_SOON_AS.match(text, max(0, w[0] - 3)) and not _ASAP.match(text, w[0] - 3))
        ],
    )
    f.each(
        "unverifiable-outcome",
        unquantified(_in(st.predicate_spans, _spans(_UNVERIFIABLE), text)),
    )
    # About what is required, not about when: "If a timeout occurs" needs no threshold.
    f.each("missing-threshold", unquantified(_in(st.main_spans, _spans(_THRESHOLD), text)))
    f.each("absolute", _in(st.main_spans, _spans(_ABSOLUTE), text))

    if st.head is None and st.sentence_spans:
        a, b = _trim(text, *st.sentence_spans[0], _END_PUNCTUATION)
        if a == b:  # all punctuation, as "???"
            a, b = _trim(text, *st.sentence_spans[0])
        # An empty span: the whole sentence is the evidence, and it hides no other issue.
        if _clause_like(text, st.main_spans):
            # A verb outside the lists, or another language: uncertain, so not critical.
            f.add("unrecognised-behaviour", a, a, text[a:b])
        else:  # only conditions, a noun phrase, a single word: certainly no behaviour
            why = "No obligation (such as 'shall' or 'must') or action is recognised"
            f.add("missing-response", a, a, text[a:b], why=why)
    for a, b in st.sentence_spans:
        main = [(x, y) for x, y in st.main_spans if a <= x < b]
        modal = next((m for x, y in main if (m := _MODAL.search(text, x, y))), None)
        if modal and not any(text[max(x, modal.end()) : y].strip(" ,") for x, y in main):
            evidence = " ".join(modal.group(0).split())
            why = f"Nothing follows '{evidence}'"
            f.add("missing-response", modal.start(), modal.end(), why=why)
    f.each("placeholder", _in(everywhere, _spans(_PLACEHOLDER), text))
    if st.actorless:
        f.add("missing-actor", *st.actorless)
    f.each("passive-voice", _in(st.predicate_spans, words.passive, text))
    f.each(
        "undefined-reference",
        [
            (a, b, w)
            for a, b, w in _spans(_UNDEFINED_REFERENCE)(text)
            if not w.lower().endswith(("former", "latter")) or _PRONOUN_USE.match(text, b)
        ],
    )

    if len(st.sentence_spans) > 1:
        f.add("multiple-sentences", *st.sentence_spans[1])
    obligations = [
        m
        for x, y in st.main_spans
        for m in _OBLIGATION.finditer(text, x, y)
        if not any(q < m.start() < r for q, r in quoted)
    ]
    # A modal in what the first obligation reports ("display a message stating that
    # the password must ...") is content, not a second obligation.
    obligations = obligations[:1] + [
        m
        for p, m in zip(obligations, obligations[1:], strict=False)
        if not _reported(text, p.end(), m.start())
    ]
    if len(obligations) > 1:
        f.add("multiple-obligations", obligations[1].start(), obligations[1].end())
    # ", if possible, retry" is an escape clause set off by commas, not a second action.
    f.each(
        "joined-response",
        [
            j
            for j in _in(st.predicate_spans, words.joined, text)
            if not _ESCAPE_BEFORE.search(text, max(0, j[0] - 40), j[0])
        ],
    )

    if st.sentence_spans:
        a, b = max(st.sentence_spans, key=lambda s: len(text[s[0] : s[1]].split()))
        n = len(text[a:b].split())
        if n > LONG_SENTENCE:
            f.add("long-sentence", a, b, n=n, limit=LONG_SENTENCE)
        elif n > LONG_SENTENCE_WARNING:
            f.add("long-sentence", a, b, n=n, limit=LONG_SENTENCE_WARNING,
                  kind=POTENTIAL, severity=LOW)  # fmt: skip
    n = sum(1 + len(words.condition_joins(c.body)) for c in st.clauses)
    if n > MAX_CONDITIONS:
        first, last = st.clauses[0], st.clauses[-1]
        evidence = "; ".join(st.conditions)
        f.add("too-many-conditions", first.start, last.end, evidence, n=n, limit=MAX_CONDITIONS)
    for c in st.clauses:  # a chain was cut into clauses; what is left is nested
        f.each(
            "nested-conditions",
            [
                (m.start(), m.end(), m.group(0))
                for m in _CHAIN.finditer(text, c.start, c.end)
                if not words._ESCAPE.match(text, m.start(), c.end)
            ],
        )
    f.each("wordy-phrase", _in(everywhere, _spans(_WORDY), text))

    issues = [
        i
        for i in f.issues
        if i.rule not in WORDING_RULES or not any(q <= i.start and i.end <= r for q, r in quoted)
    ]
    order = {name: n for n, name in enumerate(DIMENSIONS)}
    rank = {name: n for n, name in enumerate(RULES)}
    return sorted(issues, key=lambda i: (order[i.dimension], i.start, rank[i.rule]))


def _spans(pattern: re.Pattern[str]):
    return lambda text: [(m.start(), m.end(), m.group(0)) for m in pattern.finditer(text)]


# ---------------------------------------------------------------- scoring

# When the first rule is found in the same place (overlapping text, or the same
# clause or action), the second adds nothing: the same defect seen twice.
SUBSUMES = {
    "multiple-sentences": ("multiple-obligations",),
    "and-or": ("mixed-and-or", "joined-response"),
    "vague-term": ("missing-threshold",),
    "unmeasurable": ("missing-threshold",),
    "unverifiable-outcome": ("missing-threshold",),
    "placeholder": ("missing-threshold", "missing-response", "unrecognised-behaviour"),
    "too-many-conditions": ("nested-conditions",),
    "missing-actor": ("passive-voice",),
}
# Rules whose evidence is a whole sentence, a clause, a set of clauses or another requirement:
# they take no part in resolving overlapping evidence.
_WIDE = frozenset(
    {"multiple-sentences", "long-sentence", "too-many-conditions", "mixed-and-or"}
    | {r for r, v in RULES.items() if v.dimension == "consistency"}
)


def weighted(pairs) -> int | None:
    """The weighted mean of (weight, score) pairs in tenths of a point, rounded
    half up with integers only (no float, no banker's rounding)."""
    pairs = [(w, s) for w, s in pairs if w > 0]
    total = sum(w for w, _ in pairs)
    if not total:
        return None
    return (sum(w * s for w, s in pairs) * 20 + total) // (2 * total)


def _penalise(issues: list[Issue]) -> None:
    """One occurrence of a rule costs its penalty; the second and third half of it
    each; more cost nothing (at most twice the penalty per rule)."""
    seen: dict[str, int] = {}
    for i in issues:
        if i.suppressed_by:
            i.penalty = 0
            continue
        n = seen[i.rule] = seen.get(i.rule, 0) + 1
        base = PENALTIES[(i.kind, i.severity)]
        i.penalty = base if n == 1 else base // 2 if n <= 3 else 0


def _scopes(st: Statement):
    """Where each clause or action of a statement starts: sentences, condition
    clauses, the main clause after them, and each joined action."""
    bounds = {a for a, _ in st.sentence_spans}
    bounds |= {x for c in st.clauses for x in (c.start, c.end)}
    bounds |= {a for a, _, _ in _in(st.predicate_spans, words.joined, st.text)}
    bounds = sorted(bounds)
    return lambda pos: bisect.bisect_right(bounds, pos)


def _resolve(issues: list[Issue], st: Statement | None = None) -> None:
    """Suppress the issues that would count one defect twice: those a found rule
    subsumes in the same place, then the less severe of two issues on overlapping
    text."""
    scope = _scopes(st) if st is not None else (lambda pos: 0)
    for rule, subsumed in SUBSUMES.items():
        for s in (i for i in issues if i.rule == rule):
            for i in issues:
                if (
                    i.rule in subsumed
                    and not i.suppressed_by
                    and ((s.start < i.end and i.start < s.end) or scope(s.start) == scope(i.start))
                ):
                    i.suppressed_by = rule
    rank = {name: n for n, name in enumerate(RULES)}
    kept: list[Issue] = []
    for i in sorted(
        (i for i in issues if not i.suppressed_by and i.rule not in _WIDE),
        key=lambda i: (-PENALTIES[(i.kind, i.severity)], rank[i.rule], i.start),
    ):
        winner = next((k for k in kept if k.start < i.end and i.start < k.end), None)
        if winner is not None and winner.rule != i.rule:
            i.suppressed_by = winner.rule
        else:
            kept.append(i)


def scoring(weights: dict[str, int], pass_score: int, disabled) -> dict:
    """The scoring settings, echoed with every result."""
    return {
        "weights": {d: weights.get(d, 0) for d in DIMENSIONS},
        "pass_score": pass_score,
        "disabled_rules": sorted(set(disabled)),
    }


def assess(
    text: str,
    *,
    vague_extra=(),
    vague_ignore=(),
    disabled=(),
    weights: dict[str, int] | None = None,
    pass_score: int = DEFAULT_PASS_SCORE,
    related=(),
) -> Assessment:
    """Score one requirement. `related` holds (label, text) pairs of the
    requirements it belongs with, for Consistency; without them Consistency is
    not assessed."""
    weights = DEFAULT_WEIGHTS if weights is None else weights
    disabled = set(disabled)
    st = segment(text)
    if not re.search(r"[^\W_]", st.text) and not _PLACEHOLDER.search(st.text):
        why = "no requirement text" if not st.text else "no words to assess"
        return Assessment(
            st.text,
            NOT_ASSESSED,
            None,
            [DimensionResult(d, weights.get(d, 0), NOT_ASSESSED, None, why) for d in DIMENSIONS],
            reason=why,
        )
    issues = [i for i in detect(st, vague_extra, vague_ignore) if i.rule not in disabled]
    related = [(label, " ".join(t.split())) for label, t in related if t and t.strip()]
    if related:
        issues += [i for i in consistency(st, related) if i.rule not in disabled]
    order = {name: n for n, name in enumerate(DIMENSIONS)}
    rank = {name: n for n, name in enumerate(RULES)}
    issues.sort(key=lambda i: (order[i.dimension], i.start, rank[i.rule]))
    _resolve(issues, st)
    _penalise(issues)

    dimensions = []
    for d in DIMENSIONS:
        weight = weights.get(d, 0)
        if all(r in disabled for r, v in RULES.items() if v.dimension == d):
            why = "every rule of this dimension is disabled"
            dimensions.append(DimensionResult(d, weight, NOT_ASSESSED, None, why))
            continue
        if d == "consistency" and not related:
            why = "needs related requirements (same ticket or feature file)"
            dimensions.append(DimensionResult(d, weight, NOT_ASSESSED, None, why))
            continue
        mine = [i for i in issues if i.dimension == d]
        penalty = sum(i.penalty for i in mine)
        score = max(0, 100 - penalty)
        critical = any(i.severity == CRITICAL and not i.suppressed_by for i in mine)
        status = PASS if score >= pass_score and not critical else FAIL
        reason = None
        if d == "consistency" and not penalty:
            reason = f"no conflict detected among {len(related) + 1} requirements"
        dimensions.append(DimensionResult(d, weight, status, score, reason, penalty))

    score = weighted((d.weight, d.score) for d in dimensions if d.status != NOT_ASSESSED)
    result = Assessment(st.text, PASS, score, dimensions, issues)
    if score is None:
        result.reason = "no dimension with a weight above 0 could be assessed"
    # A critical issue fails the requirement whatever the weights.
    if result.critical:
        result.status = FAIL
    elif score is None:
        result.status = NOT_ASSESSED
    elif score < pass_score * 10 or any(d.weight and d.status == FAIL for d in dimensions):
        result.status = FAIL
    return result


_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_HYPHENATED = re.compile(r"(?<![\w-])[^\W_]+(?:-[^\W_]+)+(?![\w-])")


def _shape(st: Statement) -> tuple[str, frozenset[str], str] | None:
    """(actor, conditions, predicate), normalised, or None with no modal verb."""
    if st.modal is None:
        return None
    main = next(((a, b) for a, b in st.main_spans if a <= st.modal[0] < b), None)
    if main is None:
        return None
    actor = st.text[main[0] : st.modal[0]].strip(" ,").lower()
    conditions = frozenset(" ".join(c.lower().split()) for c in st.conditions)
    return actor, conditions, st.predicate.lower().rstrip(_END_PUNCTUATION).strip()


_VERB_BEFORE = re.compile(
    r"(?<![\w-])(?:to|not|shall|must|should|will|would|may|can|could|cannot)\s+$", re.I
)


def _spellings(text: str, parts: list[str]) -> list[re.Match[str]]:
    """Where a term is written, hyphenated, spaced or closed up. A spaced form
    after 'to' or a modal verb is the verb ("to sign in"), not the noun ("sign-in")."""
    sep = r"(?:-|\s+)?"
    pattern = rf"(?<![\w-]){sep.join(re.escape(p) for p in parts)}(?![\w-])"
    return [
        m
        for m in re.finditer(pattern, text, re.I)
        if not (" " in m.group(0) and _VERB_BEFORE.search(text, 0, m.start()))
    ]


def consistency(st: Statement, related) -> list[Issue]:
    """Conflicts with related requirements: opposite responses or different numbers
    under the same actor and conditions, and one term spelt several ways. Only
    near-identical statements are compared; a contradiction worded differently is
    not detected."""
    f = _Found(st)
    mine = _shape(st)
    span = st.predicate_spans[0] if st.predicate_spans else (0, len(st.text))
    for label, text in related:
        theirs = _shape(segment(text))
        if mine is None or theirs is None or mine[:2] != theirs[:2] or mine[2] == theirs[2]:
            continue
        a, b = mine[2], theirs[2]
        if a == f"not {b}" or b == f"not {a}":
            f.add("conflicting-response", *span, other=label)
        elif _NUMBER.sub("#", a) == _NUMBER.sub("#", b):
            f.add("conflicting-value", *span, other=label)

    terms: dict[str, list[str]] = {}
    for text in (st.text, *(t for _, t in related)):
        for m in _HYPHENATED.finditer(text):
            if m.group(0).replace("-", "").isdigit():
                continue  # a range, "1-2", not a term
            terms.setdefault(m.group(0).lower().replace("-", ""), m.group(0).lower().split("-"))
    for _, parts in sorted(terms.items()):
        here = _spellings(st.text, parts)
        if not here:
            continue
        own = {" ".join(m.group(0).lower().split()) for m in here}
        elsewhere = {
            " ".join(m.group(0).lower().split()) for _, t in related for m in _spellings(t, parts)
        }
        if others := sorted(elsewhere - own):
            variants = ", ".join(f"'{v}'" for v in others)
            f.add("inconsistent-term", here[0].start(), here[0].end(), variants=variants)
    return f.issues


def ruleset_digest() -> str:
    """A fingerprint of everything a score depends on, pinned by a test so that
    RULESET_VERSION changes whenever a score's meaning does."""
    import hashlib
    import json

    data = {
        "rules": {r: [v.dimension, v.kind, v.severity, v.message, v.review]
                  for r, v in RULES.items()},
        "penalties": [[k, s, n] for (k, s), n in PENALTIES.items()],
        "weights": DEFAULT_WEIGHTS,
        "pass_score": DEFAULT_PASS_SCORE,
        "subsumes": SUBSUMES,
        "limits": [LONG_SENTENCE, LONG_SENTENCE_WARNING, MAX_CONDITIONS, NUMBER_WINDOW],
        "patterns": [_MODAL.pattern, _KEYWORD, _ASAP.pattern, _CHAIN.pattern,
                     _RELATIVE.pattern, _SUBJECT_START.pattern, _FINITE.pattern,
                     _PLACEHOLDER.pattern, _PRONOUN_USE.pattern, _CONJUNCTION.pattern,
                     _QUOTED.pattern, _REPORTING.pattern, _BOUNDARY.pattern,
                     _VERB_BEFORE.pattern, _DOTTED.pattern, _BEFORE_OBJECT.pattern, _WORD.pattern,
                     _PHRASAL.pattern, _DETERMINER.pattern, _DEFINITION.pattern,
                     _MEASUREMENT.pattern],
        "words": [
            words.VAGUE_TERMS, words.UNMEASURABLE, words.ESCAPE_CLAUSES, words._VERBS,
            sorted(words._NOUN_OR_VERB), words._IRREGULAR,
            UNVERIFIABLE, THRESHOLD_TERMS, ABSOLUTES, PLACEHOLDERS, UNDEFINED_REFERENCES,
            WORDY_PHRASES, OBLIGATIONS, OBLIGATION_MARKERS, FINITE_VERBS,
            sorted(_NOT_PLURAL), sorted(_NOT_SUBJECT), sorted(words._ABBREVIATIONS),
            sorted(_NOT_IMPERATIVE), sorted(WORDING_RULES), [DEFINITION_WORDS],
            sorted(IMPERATIVE_VERBS),
        ],
    }  # fmt: skip
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
