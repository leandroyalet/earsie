"""Single-requirement quality rules. All are warnings by default."""

from __future__ import annotations

import re
from collections.abc import Iterable

from .ears import UBIQUITOUS, Parsed
from .model import WARNING, Finding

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
_CLAUSE_WORD = re.compile(r"(?<![\w-])(when|while|during|if)(?![\w-])", re.I)


def _joined(response: str) -> re.Match[str] | None:
    for m in _JOINED.finditer(response):
        if m.group(1).lower() not in _NOUN_OR_VERB or _OBJECT_START.match(response, m.end()):
            return m
    return None


def _found(pattern: re.Pattern[str], text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0).lower() for m in pattern.finditer(text)))


def _quote(words: list[str]) -> str:
    return ", ".join(f"'{w}'" for w in words)


def quality(
    p: Parsed, vague_extra: Iterable[str] = (), vague_ignore: Iterable[str] = ()
) -> list[Finding]:
    out: list[Finding] = []

    def warn(rule: str, message: str, confidence: str = "high") -> None:
        out.append(Finding(rule, WARNING, message, confidence))

    sentence, response = p.text, p.response or ""

    ignore = {t.lower() for t in vague_ignore}
    vague_list = [t for t in (*VAGUE_TERMS, *vague_extra) if t.lower() not in ignore]
    if vague_list and (vague := _found(_terms(vague_list), sentence)):
        warn("vague-term", f"Vague wording: {_quote(vague)}. State something that can be tested.")

    if len(_SHALL.findall(sentence)) > 1:
        warn("multiple-shall", "More than one 'shall'; write one requirement per sentence.")

    if _AND_OR.search(sentence):
        warn("joined-response", "'and/or' is ambiguous; write separate requirements.")
    elif m := _joined(response):
        warn(
            "joined-response",
            f"The response seems to join several actions ('{m.group(0).strip()}'); "
            "consider one requirement per action.",
            "low",
        )

    if not re.search(r"\d", sentence) and (words := _found(_UNMEASURABLE, sentence)):
        warn("unmeasurable", f"No measurable quantity for {_quote(words)}; give a number and unit.")

    if escapes := _found(_ESCAPE, sentence):
        warn("escape-clause", f"Escape clause {_quote(escapes)} makes the requirement optional.")

    if p.pattern == UBIQUITOUS and response.lower().startswith("not "):
        warn(
            "negative-ubiquitous",
            "'shall not' with no condition; check whether a positive or conditional "
            "requirement states the intent more testably.",
        )

    if pronouns := _found(_PRONOUN, response):
        warn("pronoun", f"Pronoun {_quote(pronouns)} in the response; name what it refers to.")

    if (m := _PASSIVE.search(response)) and not _BY.search(response[m.end() :]):
        warn(
            "passive-voice",
            f"Possible passive voice with no actor ('{m.group(0)}'); say who or what acts.",
            "low",
        )

    if m := _CLAUSE_WORD.search(response):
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

    return out
