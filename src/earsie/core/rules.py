"""Single-requirement quality rules. All are warnings by default.

Besides the usual quality checks, some rules come from the known limits of
EARS: one sentence per requirement, one trigger, no more than three
conditions, and no formulas or architectural constraints, which EARS states
poorly. Those requirements are better as a formula, a decision table, a
state diagram or a recorded constraint (see also services/check.py).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .ears import UBIQUITOUS, Parsed
from .gherkin import GHERKIN_WARNINGS
from .model import WARNING, Finding
from .policy import POLICY_RULES

QUALITY_RULES = (
    "vague-term",
    "multiple-shall",
    "joined-response",
    "unmeasurable",
    "escape-clause",
    "negative-ubiquitous",
    "pronoun",
    "passive-voice",
    "misplaced-clause",
    "multiple-sentences",
    "multiple-triggers",
    "too-many-conditions",
    "formula",
    "constraint",
)

# Every rule whose severity earsie.toml may set under [rules]. EARS syntax and
# file-format rules are always errors and are not listed.
CONFIGURABLE_RULES = (
    *QUALITY_RULES,
    "decision-table",
    "state-machine",
    "duplicate-requirement",
    "source-changed",
    "snapshot-missing",
    "approval-unrecorded",
    *POLICY_RULES,
    *(r for r in GHERKIN_WARNINGS if r != "approval-unrecorded"),
)

MAX_CONDITIONS = 3  # past three, an EARS sentence becomes unwieldy

_ABBREVIATIONS = frozenset(
    "e.g i.e etc approx vs cf incl no nr min max mr mrs ms dr prof st jr sr".split()
)

VAGUE_TERMS = (
    "fast", "easy", "easily", "user-friendly", "simple", "efficient", "efficiently",
    "flexible", "robust", "seamless", "seamlessly", "intuitive", "adequate", "appropriate",
    "as appropriate", "sufficient", "reasonable", "reasonably", "normally",
    "etc", "and so on", "state-of-the-art", "optimal", "timely", "as needed", "modern",
    "friendly", "clearly", "properly", "correctly", "gracefully", "secure way",
)  # fmt: skip

UNMEASURABLE = (
    "quickly", "slowly", "rapidly", "promptly", "instantly", "soon", "large", "small",
    "big", "many", "few", "several", "high", "low", "long", "short", "frequently",
    "often", "rarely", "minimal", "maximal", "significant",
)  # fmt: skip

ESCAPE_CLAUSES = (
    "if possible", "where possible", "when possible", "as far as possible",
    "as much as possible", "to the extent possible", "if feasible", "where feasible",
    "if practical", "where practical", "if practicable", "where practicable",
    "if applicable", "where applicable", "if necessary", "unless otherwise",
)  # fmt: skip

_VERBS = (
    "abort accept activate add alert allow apply block calculate cancel clear close create "
    "deactivate decrement delete disable discard display emit enable encrypt execute export "
    "forward generate hide ignore import increment initiate issue keep load lock log maintain "
    "mark notify open pause perform persist play present prevent print provide publish queue "
    "raise read receive record redirect refresh reject remove report request reset respond "
    "restore resume retry return route save schedule send set show start stop store switch "
    "terminate transmit trigger turn unlock update validate verify write"
).split()

_IRREGULAR = (
    "sent shown written kept held made done given taken set put read built run begun chosen "
    "drawn found known left lost paid seen sold told thrown withdrawn hidden driven broken "
    "cut shut reset"
).split()


def _terms(terms: Iterable[str]) -> re.Pattern[str]:
    alt = "|".join(re.escape(t) for t in sorted(set(terms), key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{alt})(?![\w-])", re.I)


_SHALL = re.compile(r"(?<![\w-])shall(?![\w-])", re.I)
_UNMEASURABLE = _terms(UNMEASURABLE)
_ESCAPE = _terms(ESCAPE_CLAUSES)
_PRONOUN = _terms(["it", "they", "them", "its", "their", "itself", "themselves"])
_AND_OR = re.compile(r"\band/or\b", re.I)
_JOINED = re.compile(
    rf"(?:\band|\bor|\bthen|[,;])\s+(?:also\s+|then\s+)?({'|'.join(_VERBS)})\b", re.I
)
_PASSIVE = re.compile(
    rf"\b(?:be|is|are|been|being)\s+(?:\w+ly\s+)?(\w+ed|{'|'.join(_IRREGULAR)})\b", re.I
)
_BY = re.compile(r"\bby\b", re.I)
# Words in _VERBS that are just as often nouns ("the summary and report"). They count as
# a joined action only when an object follows ("and report the total").
_NOUN_OR_VERB = frozenset(
    "alert block display export import issue load lock log mark play print queue read "
    "record report request reset return schedule set show start stop store switch "
    "trigger turn update".split()
)
_OBJECT_START = re.compile(
    r"\s+(?:a|an|the|each|every|all|any|its|their|this|that|these|those|one|no|\d+)\b", re.I
)
_CLAUSE_WORD = re.compile(r"(?<![\w-])(when|while|during|if|unless)(?![\w-])", re.I)
_SENTENCE_END = re.compile(r"(\S+?)([.!?;])\s+(?=\S)")
_CONDITION_JOIN = re.compile(r",|\band\b|\bor\b", re.I)
_OR = re.compile(r"\bor\b", re.I)
_FORMULA = re.compile(
    r"(?<![<>!=])=(?!=)|[×÷]|\s[*+]\s|\b(?:calculated|computed) as\b|\bthe sum of\b"
    r"|\b(?:multiplied|divided) by\b|\bformula\b",
    re.I,
)
_CONSTRAINT = re.compile(
    r"^(?:be (?:written|implemented|built|developed|coded) (?:in|with)|be based on"
    r"|depend on|run on|be (?:deployed|hosted) (?:on|in|to)|comply with|conform to"
    r"|be (?:compliant|compatible) with)\b",
    re.I,
)


Span = tuple[int, int, str]  # (start, end, the text between them)


def _spans(pattern: re.Pattern[str], text: str) -> list[Span]:
    return [(m.start(), m.end(), m.group(0)) for m in pattern.finditer(text)]


# Detectors: where a word-level rule matches, as spans of the text given. They are
# shared by the rules below and by core/quality.py; guards that need the whole
# requirement (a digit anywhere, the EARS response) stay with the caller.


def vague(text: str, extra: Iterable[str] = (), ignore: Iterable[str] = ()) -> list[Span]:
    skip = {t.lower() for t in ignore}
    terms = [t for t in (*VAGUE_TERMS, *extra) if t.lower() not in skip]
    return _spans(_terms(terms), text) if terms else []


def unmeasurable(text: str) -> list[Span]:
    return _spans(_UNMEASURABLE, text)


def escapes(text: str) -> list[Span]:
    return _spans(_ESCAPE, text)


def pronouns(text: str) -> list[Span]:
    return _spans(_PRONOUN, text)


def and_or(text: str) -> list[Span]:
    return _spans(_AND_OR, text)


def passive(text: str) -> list[Span]:
    """The first passive construction, when no 'by' (an actor) follows it."""
    m = _PASSIVE.search(text)
    if m and not _BY.search(text[m.end() :]):
        return [(m.start(), m.end(), m.group(0))]
    return []


def joined(text: str) -> list[Span]:
    """Actions joined by 'and', 'or', 'then' or a comma. Words that are as often
    nouns as verbs count only when an object follows them."""
    return [
        (m.start(), m.end(), m.group(0))
        for m in _JOINED.finditer(text)
        if m.group(1).lower() not in _NOUN_OR_VERB or _OBJECT_START.match(text, m.end())
    ]


def sentence_spans(text: str) -> list[Span]:
    """The sentences of a text; abbreviations such as 'e.g.' do not end one."""
    out: list[Span] = []
    start = len(text) - len(text.lstrip())
    for m in _SENTENCE_END.finditer(text):
        if m.group(1).lower() in _ABBREVIATIONS or m.group(0).rstrip().endswith("???"):
            continue  # "e.g.", "Mr.", and "???" (a placeholder) end no sentence
        out.append((start, m.end(2), text[start : m.end(2)]))
        start = m.end()
    end = len(text.rstrip())
    if start < end:
        out.append((start, end, text[start:end]))
    return out


def condition_joins(body: str) -> list[Span]:
    """The commas, 'and's and 'or's that join conditions in a clause body."""
    return _spans(_CONDITION_JOIN, body)


def _distinct(spans: list[Span]) -> list[str]:
    return list(dict.fromkeys(f.lower() for _, _, f in spans))


def _quote(words: list[str]) -> str:
    return ", ".join(f"'{w}'" for w in words)


def quality(
    p: Parsed, vague_extra: Iterable[str] = (), vague_ignore: Iterable[str] = ()
) -> list[Finding]:
    out: list[Finding] = []

    def warn(rule: str, message: str, confidence: str = "high") -> None:
        out.append(Finding(rule, WARNING, message, confidence))

    sentence, response = p.text, p.response or ""

    if terms := _distinct(vague(sentence, vague_extra, vague_ignore)):
        warn("vague-term", f"Vague wording: {_quote(terms)}. State something that can be tested.")

    if len(_SHALL.findall(sentence)) > 1:
        warn("multiple-shall", "More than one 'shall'; write one requirement per sentence.")

    if and_or(sentence):
        warn("joined-response", "'and/or' is ambiguous; write separate requirements.")
    elif actions := joined(response):
        warn(
            "joined-response",
            f"The response seems to join several actions ('{actions[0][2].strip()}'); "
            "consider one requirement per action.",
            "low",
        )

    if not re.search(r"\d", sentence) and (words := _distinct(unmeasurable(sentence))):
        warn("unmeasurable", f"No measurable quantity for {_quote(words)}; give a number and unit.")

    if phrases := _distinct(escapes(sentence)):
        warn("escape-clause", f"Escape clause {_quote(phrases)} makes the requirement optional.")

    if p.pattern == UBIQUITOUS and response.lower().startswith("not "):
        warn(
            "negative-ubiquitous",
            "'shall not' with no condition; check whether a positive or conditional "
            "requirement states the intent more testably.",
        )

    if words := _distinct(pronouns(response)):
        warn("pronoun", f"Pronoun {_quote(words)} in the response; name what it refers to.")

    if found := passive(response):
        warn(
            "passive-voice",
            f"Possible passive voice with no actor ('{found[0][2]}'); say who or what acts.",
            "low",
        )

    if (m := _CLAUSE_WORD.search(response)) and m.group(1).lower() == "unless":
        warn(
            "misplaced-clause",
            "'unless' after 'shall' hides a condition; EARS has no Unless clause, so state it "
            "as an If ... then or a While clause before the subject.",
        )
    elif m:
        warn(
            "misplaced-clause",
            f"'{m.group(1)}' after 'shall'; if it is a condition, move it before the subject "
            f"as its own clause.",
            "low",
        )
    else:
        for keyword, body in p.clauses:
            if m := _CLAUSE_WORD.search(body):
                warn(
                    "misplaced-clause",
                    f"'{m.group(1)}' inside the {keyword.capitalize()} clause; if it starts a "
                    "new clause, put a comma before it.",
                    "low",
                )
                break

    _limits(p, warn)
    return out


def _sentences(text: str) -> int:
    return max(1, len(sentence_spans(text)))


def conditions(p: Parsed) -> int:
    """How many conditions the clauses join, counting 'and', 'or' and commas."""
    return sum(1 + len(condition_joins(body)) for _, body in p.clauses)


def _limits(p: Parsed, warn) -> None:
    """Where a requirement goes past what EARS states well."""
    response = p.response or ""
    if _sentences(p.text.rstrip(".")) > 1:
        warn("multiple-sentences", "More than one sentence; a requirement is a single sentence.")
    for keyword, body in p.clauses:
        if keyword == "when" and _OR.search(body):
            warn(
                "multiple-triggers",
                "The When clause joins triggers with 'or'; EARS has at most one trigger per "
                "requirement, so consider one requirement per trigger.",
                "low",
            )
    if (n := conditions(p)) > MAX_CONDITIONS:
        warn(
            "too-many-conditions",
            f"{n} conditions in one sentence; EARS gets hard to read past {MAX_CONDITIONS}. "
            "Split the requirement, or give the combinations as a decision table in the notes.",
            "low",
        )
    if m := _FORMULA.search(p.text):
        warn(
            "formula",
            f"This reads as a calculation ('{m.group(0).strip()}'); EARS states formulas "
            "poorly. Write the formula in the notes and have the requirement refer to it.",
            "low",
        )
    if p.pattern == UBIQUITOUS and (m := _CONSTRAINT.match(response)):
        warn(
            "constraint",
            f"This states how the system is built ('{m.group(0)}'), not what it does; EARS "
            "is meant for behaviour. Keep it only if it can be checked, otherwise record it "
            "as a constraint in the notes or an architecture decision.",
            "low",
        )
