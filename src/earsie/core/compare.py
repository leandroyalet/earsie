"""Before and after: an original requirement against what it was rewritten into.

The rewritten set may hold one requirement (one-to-one) or several (one-to-many).
Each keeps its own assessment; the set is also scored as one body, by pooling
the issues of its members ("pooled-issues"). Only a true copy collapses: the same
rule on the same evidence in the same sentence (once normalised), as when one
sentence is repeated in several requirements; a conflict between two members,
or a term spelt two ways, is also one issue. Every other issue counts, each
rule's repeats at half its penalty, as within one requirement. So splitting
neither dilutes a defect (as a mean would) nor is punished for itself (as a
minimum would).

What is compared is structural: rules, numbers, names, negations, conditions
and shared words. Whether the rewrite means the same is outside this engine and
is always reported as not assessed, for a person to judge.

Pure: no I/O. It never rewrites either side.
"""

from __future__ import annotations

import re
from collections import Counter

from .quality import (
    CRITICAL,
    DIMENSIONS,
    FAIL,
    NOT_ASSESSED,
    PASS,
    PENALTIES,
    RULES,
    Assessment,
    Issue,
    segment,
    tenths,
    weighted,
)

AGGREGATION = "pooled-issues"
SEMANTIC_EQUIVALENCE = {
    "status": NOT_ASSESSED,
    "reason": "outside the deterministic engine; needs human review",
}
# Rules whose evidence is the text itself (a sentence, a set of clauses): before
# and after, and across members, they are matched by rule alone.
TEXT_SPECIFIC = (
    "long-sentence",
    "multiple-sentences",
    "joined-response",
    "too-many-conditions",
    "nested-conditions",
)
_PAIRWISE = ("conflicting-response", "conflicting-value")
IMPROVED, UNCHANGED, REGRESSED = "improved", "unchanged", "regressed"


def issue_key(issue: Issue, label: str = "") -> tuple[str, str]:
    """What makes two issues the same one, before and after or across members."""
    if issue.rule in TEXT_SPECIFIC:
        return issue.rule, ""
    if issue.rule in _PAIRWISE:
        return issue.rule, " / ".join(sorted({label, issue.other or ""}))
    if issue.rule == "inconsistent-term":
        return issue.rule, re.sub(r"[\s-]", "", issue.evidence.lower())
    return issue.rule, " ".join(issue.evidence.lower().split())


def _cost(i: Issue) -> int:
    return PENALTIES[(i.kind, i.severity)]


def _live(a: Assessment) -> list[Issue]:
    return [i for i in a.issues if not i.suppressed_by]


def _entry(issue: Issue, members: list[str]) -> dict:
    return {
        "rule": issue.rule,
        "dimension": issue.dimension,
        "severity": issue.severity,
        "kind": issue.kind,
        "evidence": issue.evidence,
        "message": issue.message,
        "members": members,
    }


def _copy_key(issue: Issue, label: str, sentences) -> tuple[str, ...]:
    """What makes two members' issues one copied issue: the same rule and evidence
    in the same sentence; for a conflict or a term, the issue_key alone."""
    if issue.rule in _PAIRWISE or issue.rule == "inconsistent-term":
        return issue_key(issue, label)
    sentence = next((s for a, b, s in sentences if a <= issue.start < b), "")
    norm = " ".join
    return issue.rule, norm(issue.evidence.lower().split()), norm(sentence.lower().split())


def _pool(members: list[tuple[str, Assessment]], weights: dict[str, int], pass_score: int):
    """The members' issues, true copies counted once, each rule's repeats scaled as
    in one requirement, and the dimensions they give."""
    pooled: dict[tuple[str, ...], dict] = {}
    for label, a in members:
        st = segment(a.text)
        sentences = [(x, y, a.text[x:y]) for x, y in st.sentence_spans]
        for i in _live(a):
            e = pooled.setdefault(_copy_key(i, label, sentences), {"issue": i, "members": []})
            if label not in e["members"]:
                e["members"].append(label)
    order = {d: n for n, d in enumerate(DIMENSIONS)}
    rank = {r: n for n, r in enumerate(RULES)}
    entries = sorted(pooled.values(), key=lambda e: (order[e["issue"].dimension],
                                                      rank[e["issue"].rule]))  # fmt: skip
    seen: Counter[str] = Counter()
    for e in entries:
        i = e["issue"]
        base = PENALTIES[(i.kind, i.severity)]
        seen[i.rule] += 1
        n = seen[i.rule]
        e["penalty"] = base if n == 1 else base // 2 if n <= 3 else 0

    dimensions = []
    for d in DIMENSIONS:
        weight = weights.get(d, 0)
        assessed = [a.dimension(d) for _, a in members if a.dimension(d).status != NOT_ASSESSED]
        if not assessed:
            reasons = [a.dimension(d).reason for _, a in members]
            why = reasons[0] if reasons else "no rewritten requirement"
            dimensions.append({"name": d, "weight": weight, "status": NOT_ASSESSED,
                               "score": None, "reason": why, "penalty": 0})  # fmt: skip
            continue
        mine = [e for e in entries if e["issue"].dimension == d]
        penalty = sum(e["penalty"] for e in mine)
        score = max(0, 100 - penalty)
        critical = any(e["issue"].severity == CRITICAL for e in mine)
        reason = None
        if d == "consistency" and not penalty:
            reason = f"no conflict detected among {len(members)} requirements"
        dimensions.append({
            "name": d, "weight": weight,
            "status": PASS if score >= pass_score and not critical else FAIL,
            "score": score, "reason": reason, "penalty": penalty,
        })  # fmt: skip
    return entries, dimensions


def _members(members: list[tuple[str, Assessment]]) -> dict:
    scored = [(a.score, label) for label, a in members if a.score is not None]
    if not scored:
        return {"mean": None, "min": None, "lowest": None}
    n = len(scored)
    low = min(scored, key=lambda s: s[0])
    return {
        "mean": tenths((sum(s for s, _ in scored) * 2 + n) // (2 * n)),
        "min": tenths(low[0]),
        "lowest": low[1],
    }


def compare(
    before: Assessment,
    members: list[tuple[str, Assessment]],
    weights: dict[str, int],
    pass_score: int,
) -> dict:
    """The comparison report, without the relationship and the individual
    assessments, which the caller adds (it knows the IDs and EARS results)."""
    entries, after_dims = _pool(members, weights, pass_score)
    after = {d["name"]: d for d in after_dims}
    before_dims = {d.name: d for d in before.dimensions}

    compared, excluded = [], []
    for d in DIMENSIONS:
        missing = [
            f"not assessed {side}: {dim_reason}"
            for side, status, dim_reason in (
                ("before", before_dims[d].status, before_dims[d].reason),
                ("after", after[d]["status"], after[d]["reason"]),
            )
            if status == NOT_ASSESSED
        ]
        if missing:
            excluded.append({"name": d, "reason": "; ".join(missing)})
        else:
            compared.append(d)

    w = {d: weights.get(d, 0) for d in DIMENSIONS}
    s_before = weighted((w[d], before_dims[d].score) for d in compared)
    s_after = weighted((w[d], after[d]["score"]) for d in compared)
    delta = None if s_before is None or s_after is None else s_after - s_before

    def change(d: str) -> int | None:
        b, a = before_dims[d].score, after[d]["score"]
        return None if a is None or b is None else a - b

    # Every issue found before counts, even one not counted in the score (subsumed
    # by another): finding it after is not new.
    before_keys: dict[tuple[str, str], Issue] = {}
    for i in before.issues:
        before_keys.setdefault(issue_key(i), i)
    # After the rewrite, one entry per issue_key, with every member it is in.
    after_keys: dict[tuple[str, str], dict] = {}
    for e in entries:
        k = issue_key(e["issue"], e["members"][0])
        g = after_keys.setdefault(k, {"issue": e["issue"], "members": []})
        g["members"] += [m for m in e["members"] if m not in g["members"]]
        if _cost(e["issue"]) > _cost(g["issue"]):
            g["issue"] = e["issue"]  # the more severe variant, as a long sentence
    resolved = [_entry(i, []) for k, i in before_keys.items()
                if k not in after_keys and not i.suppressed_by]  # fmt: skip
    remaining = [_entry(i, after_keys[k]["members"]) for k, i in before_keys.items()
                 if k in after_keys]  # fmt: skip
    introduced = [_entry(g["issue"], g["members"]) for k, g in after_keys.items()
                  if k not in before_keys]  # fmt: skip

    # A critical issue introduced is a regression whatever the scores, even none.
    if any(i["severity"] == CRITICAL for i in introduced) or (delta is not None and delta < 0):
        verdict = REGRESSED
    elif delta is None:
        verdict = NOT_ASSESSED
    else:
        verdict = IMPROVED if delta > 0 else UNCHANGED

    loss, additions = information_loss(before.text, [a.text for _, a in members])
    pooled_score = weighted((d["weight"], d["score"]) for d in after_dims if d["score"] is not None)
    return {
        "after": {
            "aggregation": AGGREGATION,
            "score": tenths(pooled_score),
            "dimensions": after_dims,
            "critical": [
                _entry(e["issue"], e["members"]) for e in entries if e["issue"].severity == CRITICAL
            ],
            "members": _members(members),
        },
        "compared_dimensions": compared,
        "excluded_dimensions": excluded,
        "score": {"before": tenths(s_before), "after": tenths(s_after), "delta": tenths(delta)},
        "dimensions": [
            {
                "name": d,
                "before": before_dims[d].score,
                "after": after[d]["score"],
                "delta": change(d),
            }
            for d in DIMENSIONS
        ],  # fmt: skip
        "issues": {"resolved": resolved, "remaining": remaining, "introduced": introduced},
        "structural": {"information_loss": loss, "additions": additions},
        "semantic_equivalence": dict(SEMANTIC_EQUIVALENCE),
        "verdict": verdict,
    }


# ---------------------------------------------------------------- original text

_MARKER = re.compile(r"^\s*(?:#{1,6}\s+|[-*+•]\s+|\d+[.)]\s+|>\s*)+")
_HEADING = re.compile(r"\s*#{1,6}\s")
_ENDS = (".", "!", "?", ":", ";")


def prose(markdown: str) -> str:
    """A ticket description as sentences: paragraph lines joined, each list item and
    heading a sentence of its own (a period added where it has none), the markers
    dropped. Crude, but it keeps a bullet list from reading as one long sentence."""
    units: list[list[str]] = []
    current: list[str] | None = None
    for line in markdown.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            current = None
            continue
        marker = _MARKER.match(line)
        content = line[marker.end() :].strip() if marker else line.strip()
        if marker or current is None:
            current = []
            units.append(current)
        if content:
            current.append(content)
        if _HEADING.match(line):
            current = None  # a heading stands alone
    out = []
    for unit in units:
        text = " ".join(" ".join(unit).split())
        if text:
            out.append(text if text.endswith(_ENDS) else text + ".")
    return " ".join(out)


# ---------------------------------------------------------------- information loss

# A number on its own: not part of a word ("v2", "ISO-27001"), but "5-10" is two.
_NUMBER = re.compile(r"(?<![\w/.,])(?<![^\W\d_]-)\d+(?:[.,]\d+)*(?![\w/]|[.,]\d)")
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")
_NEGATION = re.compile(r"(?<![\w-])(?:not|no|never|without|cannot)(?![\w-])|n't(?!\w)", re.I)
_QUOTED = re.compile(r'"([^"\n]+)"|“([^”\n]+)”|‘([^’\n]+)’|`([^`\n]+)`|(?<!\w)\'([^\'\n]+)\'(?!\w)')
_EDGE = "\"'“”‘’`.,;:!?()[]{}<>*"
_SENTENCE_END = (".", "!", "?", ":", ";")
STOPWORDS = frozenset(
    "a an the and or nor but of to in on at by for with from as is are be been being was "
    "were it its this that these those shall must should will would may can could not no "
    "if when whenever while where then than so such each every any all some only also into "
    "onto over under within without per via up out about after before during until unless "
    "whether which who whom whose what how there their they them he she we you your our us "
    "do does did has have had need needs once".split()
)

_MESSAGES = {
    "lost-number": "'{e}' is in the original but in none of the rewritten requirements.",
    "lost-entity": "'{e}' is named in the original but in none of the rewritten requirements.",
    "lost-negation": "The original says '{e}', and no rewritten requirement has a negation; "
    "check that the meaning did not flip.",
    "lost-condition": "The original has a condition ('{e}'), and no rewritten requirement has one.",
    "uncovered-sentence": "Few words of this original sentence appear in the rewritten "
    "requirements; it may not be covered.",
    "added-number": "'{e}' is in the rewritten requirements but not in the original; check "
    "where it comes from.",
    "added-entity": "'{e}' is named in the rewritten requirements but not in the original; "
    "check where it comes from.",
}


def _warning(rule: str, evidence: str, confidence: str) -> dict:
    return {
        "rule": rule,
        "evidence": evidence,
        "message": _MESSAGES[rule].format(e=evidence),
        "confidence": confidence,
    }


def _number(n: str) -> str:
    n = n.replace(",", "") if _THOUSANDS.fullmatch(n) else n.replace(",", ".")
    whole, _, frac = n.partition(".")
    whole, frac = whole.lstrip("0") or "0", frac.rstrip("0")
    return f"{whole}.{frac}" if frac else whole


def _numbers(text: str) -> list[tuple[str, str]]:
    """(as written, normalised) for each number in the text."""
    return [(m.group(0), _number(m.group(0))) for m in _NUMBER.finditer(text)]


def _entities(text: str) -> list[tuple[str, str]]:
    """Names a rewrite should keep, with a confidence: quoted text, ALL-CAPS and
    CamelCase words, words with a digit, '/' or '_', and capitalised words that
    do not start a sentence (low confidence)."""
    out = []
    for m in _QUOTED.finditer(text):
        out.append((" ".join(next(g for g in m.groups() if g).split()), "high"))
    for line in text.split("\n"):
        start = True
        for raw in line.split():
            token = raw.strip(_EDGE)
            if not any(c.isalnum() for c in token):
                start = True  # a list or heading marker
                continue
            numeric = not re.search(r"[^\W\d_/]|[/_]", token)  # "5-10", "10:30"
            if token.lower() != "and/or" and not numeric:
                if re.search(r"[/_\d]", token):
                    out.append((token, "high"))
                elif re.fullmatch(r"[A-Z][A-Z0-9&-]+", token):
                    out.append((token, "high"))
                elif re.search(r"[a-z][A-Z]|[A-Z]{2,}[a-z]", token):
                    out.append((token, "high"))
                elif (
                    not start and not raw.startswith("(") and re.fullmatch(r"[A-Z][a-z]\w*", token)
                ):
                    out.append((token, "low"))
            start = raw.rstrip("\"'”’)").endswith(_SENTENCE_END) or bool(
                re.fullmatch(r"\d+[.)]", raw)
            )
    return out


def _present(name: str, text: str) -> bool:
    forms = {name, name + "s", name[:-1] if name.endswith("s") else name}
    gap = r"\s+"
    return any(
        re.search(rf"(?<!\w){gap.join(map(re.escape, f.split()))}(?!\w)", text, re.I) for f in forms
    )


def _content(text: str) -> set[str]:
    words = (w.lower().strip("'-") for w in re.findall(r"[A-Za-z][A-Za-z'-]*", text))
    return {
        w[:-1] if w.endswith("s") and not w.endswith("ss") and len(w) > 3 else w
        for w in words
        if len(w) >= 3 and w not in STOPWORDS
    }


def _distinct(found: list[dict]) -> list[dict]:
    seen, out = set(), []
    for f in found:
        key = (f["rule"], f["evidence"].lower())
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def information_loss(original: str, transformed: list[str]) -> tuple[list[dict], list[dict]]:
    """Deterministic, lexical warnings: what the original states that no rewritten
    requirement does, and numbers and names only the rewrite has. A paraphrase
    ("five hundred" for "500") is not recognised."""
    after = "\n".join(transformed)
    loss: list[dict] = []
    after_numbers = {n for _, n in _numbers(after)}
    loss += [_warning("lost-number", w, "high") for w, n in _numbers(original)
             if n not in after_numbers]  # fmt: skip
    loss += [_warning("lost-entity", e, c) for e, c in _entities(original)
             if not _present(e, after)]  # fmt: skip
    if (m := _NEGATION.search(original)) and not _NEGATION.search(after):
        loss.append(_warning("lost-negation", m.group(0), "low"))
    st = segment(original)
    if st.clauses and not any(segment(t).clauses for t in transformed):
        c = st.clauses[0]
        loss.append(_warning("lost-condition", f"{c.keyword} {c.body}", "low"))
    covered = _content(after)
    for sentence in st.sentences:
        words = _content(sentence)
        if len(words) >= 3 and 3 * len(words & covered) < len(words):
            loss.append(_warning("uncovered-sentence", sentence, "low"))

    before_numbers = {n for _, n in _numbers(original)}
    additions = [_warning("added-number", w, "high") for w, n in _numbers(after)
                 if n not in before_numbers]  # fmt: skip
    additions += [_warning("added-entity", e, c) for e, c in _entities(after)
                  if not _present(e, original)]  # fmt: skip
    return _distinct(loss), _distinct(additions)
